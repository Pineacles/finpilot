"""Gmail IMAP poller for Valiant bank notifications.

Reads emails from noreply@valiant.ch, parses transaction amounts and balance,
creates pending transactions and updates account balance.

Email format:
  "Belastung von CHF 30.02 auf dem Konto main. Neuer Saldo CHF 6'170.84."
  "Gutschrift von CHF 3'500.00 auf dem Konto main. Neuer Saldo CHF 9'670.84."
"""

import email
import email.utils
import imaplib
import logging
import re
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core.clock import local_date, today
from app.core.money import parse_amount
from app.models.account import Account
from app.models.ledger import Transaction
from app.services.settings import get_setting
from app.services.user_time import get_base_currency, user_timezone

logger = logging.getLogger(__name__)

PENDING_TTL_DAYS = 10  # the bank policy's time to live (this module is replaced by the live ingest)

# Pattern to parse Valiant notifications
VALIANT_PATTERN = re.compile(
    r"(Belastung|Gutschrift)\s+von\s+CHF\s+([\d']+\.\d{2})\s+"
    r"auf\s+dem\s+Konto\s+(\w+)\.\s+"
    r"Neuer\s+Saldo\s+CHF\s+([\d']+\.\d{2})\.",
    re.IGNORECASE,
)


def _parse_chf(s: str) -> Decimal:
    """Parse Swiss number format: 6'170.84 -> 6170.84"""
    return parse_amount(s)


def parse_valiant_email(body: str) -> dict | None:
    """Parse a Valiant notification email body.

    Returns: {"type": "debit"|"credit", "amount": Decimal, "account": str, "balance": Decimal}
    """
    match = VALIANT_PATTERN.search(body)
    if not match:
        return None

    txn_type = "credit" if "gutschrift" in match.group(1).lower() else "debit"
    amount = _parse_chf(match.group(2))
    account_name = match.group(3)
    balance = _parse_chf(match.group(4))

    return {
        "type": txn_type,
        "amount": amount,
        "account": account_name,
        "balance": balance,
    }


# Authentication-Results is stamped by Gmail's own servers. Only the topmost
# header whose authserv-id is Gmail's counts; a sender can add lookalike
# headers, but they land below the one Gmail inserts.
_TRUSTED_AUTHSERV = "mx.google.com"
_DKIM_PASS = re.compile(r"\bdkim=pass\b[^;]*", re.IGNORECASE)
_DKIM_DOMAIN = re.compile(r"header\.(?:d|i)=@?([A-Za-z0-9.-]+)", re.IGNORECASE)


def sender_filter_is_safe(value: str) -> bool:
    """A sender filter goes into a quoted IMAP search string: no quotes,
    backslashes or control characters (CR/LF would inject commands)."""
    return bool(value) and not any(c in '"\\' or ord(c) < 32 or ord(c) == 127 for c in value)


def _from_address(msg) -> str:
    return email.utils.parseaddr(msg.get("From", ""))[1].strip().lower()


def has_passing_dkim(msg) -> bool:
    """True when Gmail's Authentication-Results reports dkim=pass for a domain
    aligned with the From: address (same domain, or a parent or subdomain)."""
    from_addr = _from_address(msg)
    if "@" not in from_addr:
        return False
    from_domain = from_addr.rsplit("@", 1)[1]
    headers = msg.get_all("Authentication-Results") or []
    for header in headers:
        header = " ".join(str(header).split())
        authserv = header.split(";", 1)[0].strip().lower()
        if authserv != _TRUSTED_AUTHSERV:
            continue
        # Only the topmost trusted header is evaluated.
        for chunk in _DKIM_PASS.findall(header):
            m = _DKIM_DOMAIN.search(chunk)
            if not m:
                continue
            d = m.group(1).lower().strip(".")
            if from_domain == d or from_domain.endswith("." + d) or d.endswith("." + from_domain):
                return True
        return False
    return False


def sender_matches(msg, senders: list[str]) -> bool:
    """IMAP FROM is a substring search; require the actual From: address to
    match a configured sender (full address or bare domain)."""
    from_addr = _from_address(msg)
    if not from_addr:
        return False
    for s in senders:
        s = s.lower()
        if from_addr == s or ("@" not in s and from_addr.endswith("@" + s.lstrip("@"))):
            return True
    return False


async def poll_gmail(db: AsyncSession, user_id: str) -> dict:
    """Poll Gmail for new Valiant notifications.

    Settings needed:
      - gmail_address: email address (e.g. your-email@gmail.com)
      - gmail_app_password: 16-char app password
      - gmail_last_uid: last processed email UID (for incremental polling)

    Returns: {"new_transactions": int, "balance": Decimal | None, "errors": list}
    """
    gmail_addr = await get_setting(db, user_id, "gmail_address")
    gmail_pass = await get_setting(db, user_id, "gmail_app_password")

    if not gmail_addr or not gmail_pass:
        return {"new_transactions": 0, "balance": None, "errors": ["Gmail not configured"]}

    last_uid = await get_setting(db, user_id, "gmail_last_uid") or "1"

    # Configurable sender filter (default: Valiant)
    sender_filter = await get_setting(db, user_id, "gmail_sender_filter")
    senders = (
        [s.strip() for s in sender_filter.split(",") if s.strip()]
        if sender_filter
        else ["noreply@valiant.ch"]
    )
    unsafe = [s for s in senders if not sender_filter_is_safe(s)]
    if unsafe:
        logger.warning("Gmail: ignoring %d sender filter entries with illegal characters", len(unsafe))
        senders = [s for s in senders if sender_filter_is_safe(s)]
    if not senders:
        return {"new_transactions": 0, "balance": None, "errors": ["Invalid sender filter"]}

    # Find or create bank account
    result = await db.execute(select(Account).where(and_(Account.user_id == user_id, Account.kind == "bank")))
    account = result.scalar_one_or_none()
    if not account:
        account = Account(
            user_id=user_id,
            name="Valiant Bank",
            kind="bank",
            currency=await get_base_currency(db, user_id),
        )
        db.add(account)
        await db.flush()

    errors = []
    new_count = 0
    latest_balance = None
    max_uid = int(last_uid)
    tz = await user_timezone(db, user_id)

    try:
        # Connect to Gmail IMAP
        imap = imaplib.IMAP4_SSL("imap.gmail.com")
        imap.login(gmail_addr, gmail_pass)
        imap.select("INBOX")

        # Search for emails from configured senders
        # Build OR query for multiple senders
        if len(senders) == 1:
            from_query = f'FROM "{senders[0]}"'
        else:
            # IMAP OR syntax: (OR (FROM "a") (FROM "b"))
            from_query = " ".join(f'FROM "{s}"' for s in senders)
            if len(senders) > 1:
                from_query = f"OR {from_query}"

        search_query = f"({from_query} UID {int(last_uid) + 1}:*)"
        status, data = imap.uid("search", None, search_query)
        if status != "OK" or not data[0]:
            imap.logout()
            return {"new_transactions": 0, "balance": None, "errors": []}

        uids = data[0].split()
        logger.info(f"Gmail: found {len(uids)} potential new notification emails (UIDs from {last_uid})")

        for uid_bytes in uids:
            uid = int(uid_bytes)
            if uid <= int(last_uid):
                continue

            # Fetch email
            status, msg_data = imap.uid("fetch", str(uid), "(RFC822)")
            if status != "OK":
                continue

            raw_email = msg_data[0][1]
            msg = email.message_from_bytes(raw_email)

            # From: is attacker-controlled; trust the mail only when Gmail
            # verified a DKIM signature from the sender's own domain.
            if not sender_matches(msg, senders) or not has_passing_dkim(msg):
                logger.warning(f"Gmail UID {uid}: skipped, sender not verified by DKIM")
                if uid > max_uid:
                    max_uid = uid
                continue

            # Get email date
            date_str = msg.get("Date", "")
            try:
                email_date = email.utils.parsedate_to_datetime(date_str)
                txn_date = local_date(email_date, tz)
            except Exception:
                txn_date = today(tz)

            # Get body
            body = ""
            if msg.is_multipart():
                for part in msg.walk():
                    if part.get_content_type() == "text/plain":
                        charset = part.get_content_charset() or "utf-8"
                        body = part.get_payload(decode=True).decode(charset, errors="replace")
                        break
                    elif part.get_content_type() == "text/html" and not body:
                        charset = part.get_content_charset() or "utf-8"
                        body = part.get_payload(decode=True).decode(charset, errors="replace")
            else:
                charset = msg.get_content_charset() or "utf-8"
                body = msg.get_payload(decode=True).decode(charset, errors="replace")

            # Strip HTML tags if needed
            body = re.sub(r"<[^>]+>", " ", body)
            body = re.sub(r"\s+", " ", body).strip()

            parsed = parse_valiant_email(body)
            if not parsed:
                logger.debug(f"Gmail UID {uid}: not a transaction notification")
                if uid > max_uid:
                    max_uid = uid
                continue

            # Check dedup: same date + same amount + same minute = likely same transaction
            amount = -parsed["amount"] if parsed["type"] == "debit" else parsed["amount"]
            existing = await db.execute(
                select(Transaction).where(
                    and_(
                        Transaction.user_id == user_id,
                        Transaction.account_id == account.id,
                        Transaction.date == txn_date,
                        Transaction.amount == amount,
                        Transaction.status == "pending",
                    )
                )
            )
            if existing.scalar_one_or_none():
                if uid > max_uid:
                    max_uid = uid
                continue

            # Create pending transaction
            txn = Transaction(
                user_id=user_id,
                account_id=account.id,
                date=txn_date,
                status="pending",
                source="valiant_mail",
                merchant="Pending",
                amount=amount,
                currency=account.currency,
                pending_expires_at=clock.utcnow() + timedelta(days=PENDING_TTL_DAYS),
                notes_source="system",  # the poller's own note: not an edit by a person
                notes=(
                    f"Email notification | {parsed['type']} {account.currency} {parsed['amount']} "
                    f"| Balance: {account.currency} {parsed['balance']}"
                ),
            )
            db.add(txn)
            new_count += 1

            latest_balance = parsed["balance"]
            if uid > max_uid:
                max_uid = uid

            logger.info(f"Gmail UID {uid}: created pending {parsed['type']} transaction")

        imap.logout()

    except imaplib.IMAP4.error as e:
        errors.append(f"IMAP error: {e}")
        logger.error(f"Gmail IMAP error: {e}")
    except Exception as e:
        errors.append(f"Gmail poll error: {e}")
        logger.error(f"Gmail poll error: {e}", exc_info=True)

    # Save last processed UID
    if max_uid > int(last_uid):
        from app.services.settings import set_setting

        await set_setting(db, user_id, "gmail_last_uid", str(max_uid))

    await db.commit()

    return {
        "new_transactions": new_count,
        "balance": latest_balance,
        "errors": errors,
    }
