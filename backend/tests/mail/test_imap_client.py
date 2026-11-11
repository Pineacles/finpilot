"""The blocking IMAP client against the in-process fake: read only, bounded, injection safe."""

import datetime as dt
import imaplib
import socket
import ssl

import pytest

from app.mail import imap_client as ic
from app.mail.imap_client import CursorState, ImapConfig, ImapFailure
from tests.mail.fakes import PASSWORD, FakeMailbox, make_mail

TODAY = dt.date(2026, 11, 11)


def cfg(**kw) -> ImapConfig:
    base = {
        "host": "imap.example.test",
        "port": 993,
        "username": "me@example.test",
        "password": PASSWORD,
        "senders": ("noreply@bank.example",),
    }
    return ImapConfig(**{**base, **kw})


def fetch(box: FakeMailbox, cursor: CursorState | None = None, **kw):
    return ic.fetch_new(cfg(), cursor, today=TODAY, factory=box.factory(), **kw)


def test_search_for_one_and_several_senders():
    one = ic.build_search(("a@x.example",), CursorState(1, 5), TODAY)
    assert one == 'UID 6:* (FROM "a@x.example")'
    many = ic.build_search(("a@x.example", "b.example", "@c.example"), None, TODAY)
    assert many == 'SINCE 28-Oct-2026 (OR FROM "a@x.example" OR FROM "b.example" FROM "c.example")'


@pytest.mark.parametrize("bad", ['a@b.ch" OR ALL', "a@b.ch\r\nA1 DELETE INBOX", 'x") (FROM "y', "a\\b"])
def test_search_injection_in_a_sender_is_refused(bad):
    with pytest.raises(ValueError):
        ic.build_search((bad,), CursorState(1, 5), TODAY)
    box = FakeMailbox()
    with pytest.raises(ImapFailure) as raised:
        ic.fetch_new(cfg(senders=(bad,)), None, today=TODAY, factory=box.factory())
    assert raised.value.code == ic.CONFIG
    assert box.commands == []  # nothing was sent


def test_read_only_and_never_modifies():
    box = FakeMailbox()
    box.add(make_mail())
    result = fetch(box)
    assert [m.uid for m in result.messages] == [1]
    names = [c[0] for c in box.commands]
    assert "EXAMINE" in names and "SELECT" not in names
    assert not {"UID STORE", "UID COPY", "UID MOVE", "EXPUNGE", "UID EXPUNGE"} & set(names)


def test_new_cursor_scans_the_days_window_and_reports_uidnext():
    box = FakeMailbox(uidvalidity=9)
    box.add(make_mail(), uid=4)
    result = fetch(box, None)
    assert result.reset and result.uidvalidity == 9 and result.uidnext == 5
    assert "SINCE 28-Oct-2026" in next(c[1] for c in box.commands if c[0] == "UID SEARCH")


def test_incremental_search_resumes_after_last_uid():
    box = FakeMailbox(uidvalidity=7)
    for n in (1, 2, 3):
        box.add(make_mail(message_id=f"<m{n}@bank.example>"))
    result = fetch(box, CursorState(7, 2))
    assert not result.reset and [m.uid for m in result.messages] == [3]
    result = fetch(box, CursorState(7, 3))
    assert result.messages == []  # `4:*` returns the highest uid again; it is filtered out


def test_uidvalidity_change_rescans_by_date():
    box = FakeMailbox(uidvalidity=8)
    box.add(make_mail())
    result = fetch(box, CursorState(7, 500))
    assert result.reset and [m.uid for m in result.messages] == [1]


def test_oversized_message_is_skipped_and_never_downloaded():
    box = FakeMailbox()
    box.add(make_mail(message_id="<a@bank.example>"))
    box.add(make_mail(message_id="<b@bank.example>"))
    box.sizes[1] = 30 * 1024 * 1024
    result = fetch(box)
    assert [(m.uid, m.skipped) for m in result.messages] == [(1, "too_large"), (2, None)]
    assert box.downloaded == [2]


def test_batch_limit_leaves_the_rest_for_the_next_poll():
    box = FakeMailbox()
    for n in range(5):
        box.add(make_mail(message_id=f"<m{n}@bank.example>"))
    result = fetch(box, max_per_poll=3)
    assert [m.uid for m in result.messages] == [1, 2, 3] and result.more


def test_failure_mid_batch_keeps_earlier_messages():
    box = FakeMailbox()
    for n in range(3):
        box.add(make_mail(message_id=f"<m{n}@bank.example>"))
    box.fail_fetch_uid = 3
    result = fetch(box)
    assert [m.uid for m in result.messages] == [1, 2]
    assert result.failure is not None and result.failure.code == ic.TIMEOUT


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (socket.gaierror("secret host name lookup text"), ic.DNS),
        (ConnectionRefusedError("refused"), ic.REFUSED),
        (TimeoutError("timed out"), ic.TIMEOUT),
        (ssl.SSLCertVerificationError("certificate for secret.example"), ic.TLS),
        (imaplib.IMAP4.error("server said secret text"), ic.PROTOCOL),
    ],
)
def test_connect_errors_become_fixed_codes(error, code):
    box = FakeMailbox(connect_error=error)
    with pytest.raises(ImapFailure) as raised:
        fetch(box)
    assert raised.value.code == code
    assert "secret" not in str(raised.value)


def test_bad_login_is_an_auth_failure_without_server_text():
    box = FakeMailbox(login_error=True)
    with pytest.raises(ImapFailure) as raised:
        fetch(box)
    assert raised.value.code == ic.AUTH
    assert PASSWORD not in str(raised.value) and PASSWORD not in repr(cfg())


def test_unsafe_config_values_are_refused():
    box = FakeMailbox()
    for bad in (cfg(username="me\r\nA1 LOGOUT"), cfg(folder='IN"BOX'), cfg(port=0), cfg(password="")):
        with pytest.raises(ImapFailure) as raised:
            ic.fetch_new(bad, None, today=TODAY, factory=box.factory())
        assert raised.value.code == ic.CONFIG


def test_connection_report_success_and_failures_do_not_echo_the_server():
    ok = ic.check_connection(cfg(), factory=FakeMailbox().factory())
    assert ok.ok and ok.error_class is None
    bad = ic.check_connection(cfg(), factory=FakeMailbox(login_error=True).factory())
    assert not bad.ok and bad.error_class == ic.AUTH and bad.stage == "login"
    assert PASSWORD not in bad.message and "AUTHENTICATIONFAILED" not in bad.message
    down = ic.check_connection(cfg(), factory=FakeMailbox(connect_error=socket.gaierror("x")).factory())
    assert down.error_class == ic.DNS
