import datetime as dt
import email.message

from app.mail import mime
from tests.mail.fakes import make_mail

NOW = dt.datetime(2026, 11, 11, 12, 0, tzinfo=dt.UTC)


def test_plain_text_mail():
    _, raw = mime.parse_message(make_mail(), NOW)
    assert "Belastung von CHF 30.02" in raw.body_text
    assert raw.sender == "noreply@bank.example"
    assert raw.message_id == "<m1@bank.example>"
    assert raw.received_at == dt.datetime(2026, 11, 2, 10, 0, tzinfo=dt.UTC)


def test_html_only_mail_is_parsed_from_text():
    html = (
        "<html><head><style>p{color:red}</style><title>t</title></head><body>"
        "<p>Belastung von CHF 30.02 auf dem Konto <b>main</b>.</p><script>alert(1)</script>"
        "<img src='http://tracker.example/x.gif'><table><tr><td>Neuer Saldo</td><td>CHF 6&#39;170.84.</td></tr></table>"
        "</body></html>"
    )
    _, raw = mime.parse_message(make_mail(html=html), NOW)
    assert "Belastung von CHF 30.02 auf dem Konto main." in raw.body_text
    assert "Neuer Saldo CHF 6'170.84." in " ".join(raw.body_text.split())
    assert (
        "alert" not in raw.body_text and "color:red" not in raw.body_text and "tracker" not in raw.body_text
    )


def test_plain_part_is_preferred_over_html():
    msg = email.message.EmailMessage()
    msg["From"] = "a@bank.example"
    msg.set_content("plain version")
    msg.add_alternative("<p>html version</p>", subtype="html")
    _, raw = mime.parse_message(msg.as_bytes(), NOW)
    assert raw.body_text.strip() == "plain version"


def test_attachments_are_ignored():
    msg = email.message.EmailMessage()
    msg["From"] = "a@bank.example"
    msg.set_content("the body")
    msg.add_attachment("Belastung von CHF 1.00 auf dem Konto x.", subtype="plain", filename="a.txt")
    _, raw = mime.parse_message(msg.as_bytes(), NOW)
    assert raw.body_text.strip() == "the body"


def test_unknown_charset_does_not_fail():
    raw_bytes = (
        b"From: a@bank.example\nContent-Type: text/plain; charset=x-no-such-charset\n"
        b"Content-Transfer-Encoding: 8bit\n\nCaf\xc3\xa9 ok\n"
    )
    _, raw = mime.parse_message(raw_bytes, NOW)
    assert "ok" in raw.body_text


def test_latin1_and_encoded_subject():
    raw_bytes = (
        b"From: a@bank.example\nSubject: =?utf-8?q?Belastung_=C3=BC?=\n"
        b"Content-Type: text/plain; charset=iso-8859-1\nContent-Transfer-Encoding: 8bit\n\nZ\xfcrich\n"
    )
    _, raw = mime.parse_message(raw_bytes, NOW)
    assert raw.subject == "Belastung ü" and "Zürich" in raw.body_text


def test_missing_message_id_gets_a_stable_hash():
    data = b"From: a@bank.example\n\nbody\n"
    _, one = mime.parse_message(data, NOW)
    _, two = mime.parse_message(data, NOW)
    assert one.message_id == two.message_id and one.message_id.startswith("h:")


def test_future_or_missing_date_falls_back_to_now():
    _, raw = mime.parse_message(b"From: a@b.example\nDate: Mon, 02 Nov 2099 10:00:00 +0000\n\nx", NOW)
    assert raw.received_at == NOW
    _, raw = mime.parse_message(b"From: a@b.example\nDate: garbage\n\nx", NOW)
    assert raw.received_at == NOW


def test_deeply_nested_multipart_is_bounded():
    inner = "Content-Type: text/plain\n\nbody"
    for n in range(300):
        inner = f"Content-Type: multipart/mixed; boundary=b{n}\n\n--b{n}\n{inner}\n--b{n}--"
    try:
        _, raw = mime.parse_message(("From: a@b.example\n" + inner).encode(), NOW)
    except mime.MailParseError:
        return  # also acceptable: rejected as unreadable
    assert len(raw.body_text) <= mime.MAX_TEXT_CHARS
