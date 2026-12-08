"""The operator CLI (`python -m app.cli`), run in-process on the test session."""

import argparse
import io
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app import cli
from app.cli.context import Context
from app.core import clock
from app.core.database import Base
from app.core.passwords import verify_password
from app.core.tokens import sha256_hex
from app.models.account import Account
from app.models.agent_key import AgentKey
from app.models.audit import AuditLog
from app.models.categorization import Category, Merchant
from app.models.ledger import Transaction
from app.models.user import User
from app.services import audit, classifier
from app.services.auth import agent_keys
from tests.auth.conftest import post_login

PASSWORD = "correct horse battery"
EMAIL = "owner@example.test"
READ_ROUTE = "/api/agent/budgets"


class Run:
    def __init__(self, code: int, out: str, err: str) -> None:
        self.code, self.out, self.err = code, out, err


async def run(db, argv: list[str], stdin: str = "", passwords: list[str] | None = None, answers=None) -> Run:
    """Parse and execute like `main`, but on the test session and with fake terminal input."""
    out, err = io.StringIO(), io.StringIO()
    typed = iter(passwords or [])
    said = iter(answers or [])

    def ask(_prompt: str) -> str:
        try:
            return next(said)
        except StopIteration:
            raise EOFError from None

    ctx = Context(
        db=db,
        stdin=io.StringIO(stdin),
        out=out,
        err=err,
        getpass=lambda _prompt: next(typed),
        ask=ask,
    )
    code = await cli.execute(ctx, cli.build_parser().parse_args(argv))
    return Run(code, out.getvalue(), err.getvalue())


async def make_user(db, email: str = EMAIL, **extra: str) -> Run:
    argv = ["create-user", "--email", email, "--display-name", "Owner", "--password-stdin"]
    for flag, value in extra.items():
        argv += [f"--{flag.replace('_', '-')}", value]
    return await run(db, argv, stdin=PASSWORD + "\n")


async def audit_actions(db, email: str | None = None) -> list[str]:
    stmt = select(AuditLog.action).where(AuditLog.actor_kind == "cli").order_by(AuditLog.id)
    if email:
        stmt = stmt.where(AuditLog.actor_email == email)
    return list((await db.execute(stmt)).scalars())


async def test_create_user_seeds_defaults(db):
    result = await make_user(db, currency="eur", timezone="Europe/Berlin")
    assert result.code == 0, result.err
    user = (await db.execute(select(User).where(User.email == EMAIL))).scalar_one()
    assert verify_password(user.password_hash, PASSWORD)
    assert (user.base_currency, user.timezone) == ("EUR", "Europe/Berlin")
    cats = (
        await db.execute(select(func.count()).select_from(Category).where(Category.user_id == user.id))
    ).scalar_one()
    merchants = (
        await db.execute(select(func.count()).select_from(Merchant).where(Merchant.user_id == user.id))
    ).scalar_one()
    assert cats > 20 and merchants > 20
    assert PASSWORD not in result.out + result.err


async def test_create_user_without_defaults_and_duplicates(db):
    result = await run(
        db,
        ["create-user", "--email", EMAIL, "--display-name", "O", "--no-defaults", "--password-stdin"],
        stdin=PASSWORD,
    )
    assert result.code == 0
    user = (await db.execute(select(User).where(User.email == EMAIL))).scalar_one()
    assert (
        await db.execute(select(func.count()).select_from(Category).where(Category.user_id == user.id))
    ).scalar_one() == 0
    again = await make_user(db, EMAIL.upper())
    assert again.code == 1 and "already exists" in again.err


@pytest.mark.parametrize("weak", ["short", "aaaaaaaaaaaaaaaa", "owner@example.test", "x" * 1025])
async def test_weak_passwords_refused(db, weak):
    result = await run(
        db, ["create-user", "--email", EMAIL, "--display-name", "O", "--password-stdin"], stdin=weak
    )
    assert result.code == 1 and "password" in result.err
    assert (
        await db.execute(select(func.count()).select_from(User).where(User.email == EMAIL))
    ).scalar_one() == 0


async def test_create_user_password_from_stdin_not_argv(db):
    parser = cli.build_parser()
    commands = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction)).choices
    for name, sub in commands.items():
        flags = {flag for action in sub._actions for flag in action.option_strings}
        assert not {f for f in flags if "password" in f} - {"--password-stdin"}, name
    with pytest.raises(SystemExit):
        parser.parse_args(
            ["create-user", "--email", EMAIL, "--display-name", "O", "--password", "secret-secret-1"]
        )
    # prompt path: two getpass entries, mismatch is refused
    result = await run(
        db,
        ["create-user", "--email", EMAIL, "--display-name", "O"],
        passwords=[PASSWORD, "different one 123"],
    )
    assert result.code == 1 and "differ" in result.err
    ok = await run(
        db, ["create-user", "--email", EMAIL, "--display-name", "O"], passwords=[PASSWORD, PASSWORD]
    )
    assert ok.code == 0
    assert (
        await run(db, ["create-user", "--email", "b@example.test", "--display-name", "B", "--password-stdin"])
    ).code == 1


async def test_delete_user_requires_confirmation(db):
    await make_user(db)
    wrong = await run(db, ["delete-user", "--email", EMAIL], answers=["nobody@example.test"])
    assert wrong.code == 1 and "nothing was deleted" in wrong.err
    assert (await db.execute(select(User).where(User.email == EMAIL))).scalar_one_or_none() is not None
    eof = await run(db, ["delete-user", "--email", EMAIL], answers=[])  # no terminal input at all
    assert eof.code == 1
    right = await run(db, ["delete-user", "--email", EMAIL], answers=[EMAIL.upper()])
    assert right.code == 0
    assert (await db.execute(select(User).where(User.email == EMAIL))).scalar_one_or_none() is None


async def test_delete_user_removes_classifier_files(db, tmp_path: Path, monkeypatch):
    monkeypatch.setattr(classifier, "MODEL_DIR", tmp_path)
    await make_user(db)
    await make_user(db, "other@example.test")
    ids = {u.email: u.id for u in (await db.execute(select(User))).scalars()}
    mine, theirs = (
        tmp_path / f"classifier_{ids[EMAIL]}.pkl",
        tmp_path / f"classifier_{ids['other@example.test']}.pkl",
    )
    mine.write_bytes(b"x")
    theirs.write_bytes(b"x")
    assert (await run(db, ["delete-user", "--email", EMAIL, "--yes"])).code == 0
    assert not mine.exists() and theirs.exists()


async def test_delete_user_cascades_and_keeps_audit_and_other_users(db):
    await make_user(db)
    await make_user(db, "other@example.test")
    users = {u.email: u.id for u in (await db.execute(select(User))).scalars()}
    for email in (EMAIL, "other@example.test"):
        assert (
            await run(db, ["create-agent-key", "--email", email, "--name", "k", "--scope", "read"])
        ).code == 0
    assert (await run(db, ["demo-data", "--email", EMAIL])).code == 0
    await audit.record(
        db, action="auth.login_failed", actor_kind=cli.context.ActorKind.USER, user_id=users[EMAIL]
    )
    other_rows = await owned_rows(db, users["other@example.test"])
    assert (await run(db, ["delete-user", "--email", EMAIL, "--yes"])).code == 0
    assert await owned_rows(db, users[EMAIL]) == {}
    assert await owned_rows(db, users["other@example.test"]) == other_rows
    survivor = (await db.execute(select(AuditLog).where(AuditLog.action == "user.delete"))).scalar_one()
    assert survivor.user_id is None and survivor.actor_email == EMAIL and survivor.actor_kind == "cli"
    assert (
        await db.execute(select(func.count()).select_from(AuditLog).where(AuditLog.user_id == users[EMAIL]))
    ).scalar_one() == 0
    assert (
        await db.execute(
            select(AuditLog).where(AuditLog.action == "user.create", AuditLog.actor_email == EMAIL)
        )
    ).scalar_one()


async def owned_rows(db, user_id: str) -> dict[str, int]:
    """Row count per table that references this user (every table with a user_id column)."""
    counts: dict[str, int] = {}
    for table in Base.metadata.sorted_tables:
        if table.name in {"users", "audit_log"} or "user_id" not in table.c:
            continue
        n = (
            await db.execute(select(func.count()).select_from(table).where(table.c.user_id == user_id))
        ).scalar_one()
        if n:
            counts[table.name] = n
    return counts


async def test_demo_data_fills_many_tables(db):
    await make_user(db)
    uid = (await db.execute(select(User.id).where(User.email == EMAIL))).scalar_one()
    assert (await run(db, ["demo-data", "--email", EMAIL])).code == 0
    rows = await owned_rows(db, uid)
    assert {"accounts", "transactions", "budgets", "stock_positions", "agent_keys"} - set(rows) == {
        "agent_keys"
    }


async def test_reset_password_bumps_token_version_and_unlocks(db, auth_client):
    owner = auth_client.user
    owner.failed_login_count = 7
    owner.locked_until = clock.utcnow().replace(year=2099)
    await db.flush()
    version = owner.token_version
    assert (await auth_client.get("/api/auth/me")).status_code == 200
    new = "a brand new passphrase"
    result = await run(db, ["reset-password", "--email", owner.email, "--password-stdin"], stdin=new + "\n")
    assert result.code == 0, result.err
    await db.refresh(owner)
    assert owner.token_version == version + 1
    assert owner.failed_login_count == 0 and owner.locked_until is None
    assert verify_password(owner.password_hash, new)
    assert (await auth_client.get("/api/auth/me")).status_code == 401  # the old session ended
    login = await post_login(auth_client, owner.email, new)
    assert login.status_code == 200


async def test_unlock_user(db, user):
    owner = await user()
    owner.failed_login_count = 6
    owner.locked_until = clock.utcnow().replace(year=2099)
    await db.flush()
    version = owner.token_version
    assert (await run(db, ["unlock-user", "--email", owner.email])).code == 0
    await db.refresh(owner)
    assert owner.failed_login_count == 0 and owner.locked_until is None and owner.token_version == version
    assert "was not locked" in (await run(db, ["unlock-user", "--email", owner.email])).out
    assert (await run(db, ["unlock-user", "--email", "nobody@example.test"])).code == 1


async def test_create_agent_key_prints_once(db, client):
    await make_user(db)
    result = await run(
        db,
        [
            "create-agent-key",
            "--email",
            EMAIL,
            "--name",
            "assistant",
            "--scope",
            "read",
            "--expires-days",
            "30",
        ],
    )
    assert result.code == 0, result.err
    key = next(line for line in result.out.splitlines() if line.startswith("fp_r_"))
    row = (await db.execute(select(AgentKey).where(AgentKey.name == "assistant"))).scalar_one()
    assert row.key_hash == sha256_hex(key) and row.expires_at is not None
    assert key not in (row.prefix, row.name, row.key_hash)
    assert (await agent_keys.authenticate_key(db, key, clock.utcnow(), None)).id == row.id
    assert (await client.get(READ_ROUTE, headers={"X-API-Key": key})).status_code == 200
    listing = await run(db, ["list-agent-keys", "--email", EMAIL])
    assert row.prefix in listing.out and key not in listing.out
    audits = (await db.execute(select(AuditLog).where(AuditLog.action == "agent_key.create"))).scalars().all()
    assert len(audits) == 1 and key not in str(audits[0].after) and audits[0].actor_kind == "cli"
    revoked = await run(db, ["revoke-agent-key", "--id", row.id])
    assert revoked.code == 0 and key not in revoked.out
    assert (await client.get(READ_ROUTE, headers={"X-API-Key": key})).status_code == 401
    assert (await run(db, ["revoke-agent-key", "--id", "not-an-id"])).code == 1


async def test_ingest_key_needs_source(db, client):
    await make_user(db)
    base = ["create-agent-key", "--email", EMAIL, "--name", "phone", "--scope", "ingest"]
    refused = await run(db, base)
    assert refused.code == 1 and "--ingest-source" in refused.err and "fp_i_" not in refused.out
    assert (await db.execute(select(func.count()).select_from(AgentKey))).scalar_one() == 0
    ok = await run(db, [*base, "--ingest-source", "viseca_push"])
    assert ok.code == 0
    row = (await db.execute(select(AgentKey))).scalar_one()
    assert row.scope == "ingest" and row.ingest_source == "viseca_push"
    bad = await run(
        db, ["create-agent-key", "--email", EMAIL, "--name", "n", "--scope", "write", "--ingest-source", "x"]
    )
    assert bad.code == 1
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args([*base, "--ingest-source", "Bad Source!"])
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args([*base, "--ingest-source", "a", "--expires-days", "0"])


async def test_totp_enable_disable_and_recovery(db):
    import pyotp

    from app.core import totp
    from app.models.user import RecoveryCode

    await make_user(db)
    user = (await db.execute(select(User).where(User.email == EMAIL))).scalar_one()
    started = await run(db, ["enable-totp", "--email", EMAIL], answers=["000000"])
    assert started.code == 1 and "otpauth://" in started.out  # prints the URI, wrong code refused
    assert user.totp_enabled_at is None
    secret = totp.decrypt_secret(user.totp_secret_enc)
    done = await run(db, ["enable-totp", "--email", EMAIL, "--code", pyotp.TOTP(secret).now()])
    assert done.code == 0, done.err
    assert user.totp_enabled_at is not None
    n = (
        await db.execute(
            select(func.count()).select_from(RecoveryCode).where(RecoveryCode.user_id == user.id)
        )
    ).scalar_one()
    assert n == 10
    assert (await run(db, ["new-recovery-codes", "--email", EMAIL])).code == 0
    assert (await run(db, ["disable-totp", "--email", EMAIL])).code == 0
    assert user.totp_enabled_at is None and user.totp_secret_enc is None
    assert (await run(db, ["new-recovery-codes", "--email", EMAIL])).code == 1


async def test_demo_data_refuses_non_empty_user(db):
    await make_user(db)
    first = await run(db, ["demo-data", "--email", EMAIL])
    assert first.code == 0, first.err
    assert "DEMO" in first.out
    uid = (await db.execute(select(User.id).where(User.email == EMAIL))).scalar_one()

    def count():
        return db.execute(select(func.count()).select_from(Transaction).where(Transaction.user_id == uid))

    before = (await count()).scalar_one()
    assert before > 50
    refused = await run(db, ["demo-data", "--email", EMAIL])
    assert refused.code == 1 and "--force" in refused.err
    assert (await count()).scalar_one() == before
    forced = await run(db, ["demo-data", "--email", EMAIL, "--force"])
    assert (
        forced.code == 0 and (await count()).scalar_one() == before
    )  # deterministic references: no duplicates


async def test_list_users_and_run_job(db):
    await make_user(db)
    listing = await run(db, ["list-users"])
    assert EMAIL in listing.out and "off" in listing.out
    unknown = await run(db, ["run-job", "nightly"])
    assert unknown.code == 1 and "unknown job" in unknown.err
    job = await run(db, ["run-job", "session_cleanup"])
    assert job.code == 0 and "session_cleanup: ok" in job.out


async def test_every_command_writes_audit(db, tmp_path):
    commands = [
        ["create-user", "--email", EMAIL, "--display-name", "O", "--password-stdin"],
        ["list-users"],
        ["unlock-user", "--email", EMAIL],
        ["reset-password", "--email", EMAIL, "--password-stdin"],
        ["create-agent-key", "--email", EMAIL, "--name", "n", "--scope", "write"],
        ["list-agent-keys", "--email", EMAIL],
        ["demo-data", "--email", EMAIL],
        ["run-job", "session_cleanup"],
        ["backfill-creditor-refs", "--email", EMAIL],
        ["backfill-instrument-types", "--email", EMAIL],
        ["rebalance-category-colors", "--email", EMAIL],
        ["recategorize", "--email", EMAIL, "--apply", "--undo-file", str(tmp_path / "undo.json")],
    ]
    expected = [
        "user.create",
        "user.list",
        "user.unlock",
        "user.password_reset",
        "agent_key.create",
        "agent_key.list",
        "demo.generate",
        "job.run",
        "backfill.creditor_refs",
        "backfill.instrument_types",
        "colors.rebalance",
        "recategorize.rerun",
    ]
    seen: set[str] = set()
    for argv, action in zip(commands, expected, strict=True):
        before = set((await db.execute(select(AuditLog.id))).scalars())
        result = await run(db, argv, stdin=PASSWORD + "\n")
        assert result.code in (0, 2), (argv, result.err)
        new = (await db.execute(select(AuditLog).where(AuditLog.id.not_in(before)))).scalars().all()
        assert action in {r.action for r in new}, argv
        assert all(r.actor_kind == "cli" for r in new if r.action == action), argv
        seen.add(action)
    # delete-user last: its row outlives the user
    assert (await run(db, ["delete-user", "--email", EMAIL, "--yes"])).code == 0
    assert "user.delete" in await audit_actions(db, EMAIL)
    # every registered command is covered by this test
    registered = next(
        a for a in cli.build_parser()._actions if isinstance(a, argparse._SubParsersAction)
    ).choices
    covered = {c[0] for c in commands} | {"delete-user"}
    # check-config never opens the database, so it writes no audit row (see test_check_config.py)
    assert set(registered) - covered == {
        "check-config",
        "enable-totp",
        "disable-totp",
        "new-recovery-codes",
        "revoke-agent-key",
    }


async def test_agent_key_cli_expiry_default_and_no_expiry(db):
    await make_user(db)
    base = ["create-agent-key", "--email", EMAIL, "--scope", "read"]
    assert (await run(db, [*base, "--name", "dflt"])).code == 0
    assert (await run(db, [*base, "--name", "forever", "--no-expiry"])).code == 0
    dflt = (await db.execute(select(AgentKey).where(AgentKey.name == "dflt"))).scalar_one()
    forever = (await db.execute(select(AgentKey).where(AgentKey.name == "forever"))).scalar_one()
    assert dflt.expires_at is not None and forever.expires_at is None
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args([*base, "--name", "x", "--expires-days", "5", "--no-expiry"])


async def test_delete_user_redacts_audit_payloads_and_evicts_the_model(db):
    from app.services import classifier as classifier_svc

    await make_user(db)
    owner = (await db.execute(select(User).where(User.email == EMAIL))).scalar_one()
    await audit.record(
        db,
        action="transaction.update",
        actor_kind=cli.context.ActorKind.USER,
        user_id=owner.id,
        before={"merchant": "Private Clinic"},
        after={"merchant": "Private Clinic Zurich", "notes": "secret"},
    )
    classifier_svc._model_cache[owner.id] = (object(), {})  # type: ignore[assignment]
    assert (await run(db, ["delete-user", "--email", EMAIL, "--yes"])).code == 0
    assert owner.id not in classifier_svc._model_cache
    leftovers = (
        (
            await db.execute(
                select(AuditLog).where(
                    (AuditLog.actor_email == EMAIL) | (AuditLog.action == "transaction.update")
                )
            )
        )
        .scalars()
        .all()
    )
    assert leftovers and all(r.before is None and r.after is None for r in leftovers)
    assert "Private Clinic" not in str([(r.before, r.after) for r in leftovers])
    tombstone = (await db.execute(select(AuditLog).where(AuditLog.action == "user.delete"))).scalar_one()
    assert tombstone.actor_email == EMAIL and tombstone.user_id is None


async def test_rebalance_category_colors_prints_counts_only(db, user):
    owner = await user()
    acct = Account(user_id=owner.id, name="Bank", kind="bank", currency="CHF")
    db.add(acct)
    await db.flush()
    cats = []
    for name, amount in (("Secret Alpha", 300), ("Secret Beta", 200)):
        cat = Category(user_id=owner.id, name=name, type="expense", color_index=3)
        db.add(cat)
        await db.flush()
        cats.append(cat)
        db.add(
            Transaction(
                user_id=owner.id, account_id=acct.id, date=clock.utcnow().date(), merchant="m",
                amount=-amount, currency="CHF", category_id=cat.id,
            )
        )  # fmt: skip
    await db.flush()
    dry = await run(db, ["rebalance-category-colors", "--email", owner.email, "--dry-run"])
    assert dry.code == 0 and "2 categories would change colour" in dry.out
    await db.refresh(cats[1])
    assert cats[1].color_index == 3
    real = await run(db, ["rebalance-category-colors", "--email", owner.email])
    assert real.code == 0 and "2 categories changed colour" in real.out and "Secret" not in real.out
    await db.refresh(cats[1])
    assert cats[1].color_index != 3
    assert (await run(db, ["rebalance-category-colors", "--email", "nobody@example.test"])).code == 1


async def test_backfill_instrument_types_defaults_to_all_users_and_prints_counts_only(db, user, tmp_path):
    await user()
    await user()
    done = await run(db, ["backfill-instrument-types", "--dry-run"])
    assert done.code == 0 and "2 users" in done.out and "Dry run" in done.out
    from tests.fixtures.broker import SAXO_TYPES, saxo_workbook

    path = tmp_path / "export.xlsx"
    path.write_bytes(saxo_workbook(SAXO_TYPES))
    owner = await user()
    real = await run(db, ["backfill-instrument-types", "--email", owner.email, "--file", str(path)])
    assert real.code == 0 and "set 3." in real.out and "ACME" not in real.out
    assert (
        await run(db, ["backfill-instrument-types", "--email", owner.email, "--file", str(path)])
    ).out.count("set 0.") == 1
    assert (
        await run(
            db,
            ["backfill-instrument-types", "--email", owner.email, "--file", str(tmp_path / "missing.xlsx")],
        )
    ).code == 1


async def test_backfill_instrument_types_file_needs_an_email(db, user, tmp_path):
    await user()
    path = tmp_path / "export.xlsx"
    path.write_bytes(b"x")
    result = await run(db, ["backfill-instrument-types", "--file", str(path)])
    assert result.code == 1 and "--file needs --email" in result.err
