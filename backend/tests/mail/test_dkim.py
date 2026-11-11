"""Sender authentication (ported from the old poller's security tests, plus the generic-provider cases)."""

import email

import pytest

from app.mail import dkim

TRUSTED = ("mx.example.test",)


def _msg(from_hdr: str, auth_results: list[str]):
    lines = [f"Authentication-Results: {a}" for a in auth_results]
    raw = "\n".join(lines + [f"From: {from_hdr}", "Subject: x", "", "body"])
    return email.message_from_string(raw)


def test_dkim_pass_for_sender_domain():
    m = _msg(
        "Bank <noreply@bank.example>",
        [
            "mx.example.test; dkim=pass header.i=@bank.example header.s=sel header.b=abc; spf=pass smtp.mailfrom=bank.example"
        ],
    )
    assert dkim.has_passing_dkim(m, TRUSTED)


def test_dkim_fail_or_missing_rejected():
    assert not dkim.has_passing_dkim(
        _msg("a@bank.example", ["mx.example.test; dkim=fail header.i=@bank.example; spf=pass"]), TRUSTED
    )
    assert not dkim.has_passing_dkim(
        _msg("a@bank.example", ["mx.example.test; spf=pass smtp.mailfrom=bank.example"]), TRUSTED
    )
    assert not dkim.has_passing_dkim(_msg("a@bank.example", []), TRUSTED)


def test_dkim_pass_for_other_domain_rejected():
    m = _msg("noreply@bank.example", ["mx.example.test; dkim=pass header.i=@evil.example header.s=s"])
    assert not dkim.has_passing_dkim(m, TRUSTED)


def test_dkim_untrusted_authserv_rejected():
    m = _msg("noreply@bank.example", ["evil.example; dkim=pass header.i=@bank.example"])
    assert not dkim.has_passing_dkim(m, TRUSTED)


def test_forged_header_below_provider_header_is_ignored():
    m = _msg(
        "noreply@bank.example",
        [
            "mx.example.test; dkim=fail header.i=@bank.example",
            "mx.example.test; dkim=pass header.i=@bank.example",
        ],
    )
    assert not dkim.has_passing_dkim(m, TRUSTED)


def test_forged_trusted_looking_header_below_a_foreign_one_still_counts_only_trusted():
    # a foreign hop's header above the provider's is skipped; the provider's own decides
    m = _msg(
        "noreply@bank.example",
        [
            "relay.example; dkim=pass header.i=@bank.example",
            "mx.example.test; dkim=fail header.i=@bank.example",
        ],
    )
    assert not dkim.has_passing_dkim(m, TRUSTED)


def test_no_trusted_authserv_configured_trusts_nothing():
    m = _msg("noreply@bank.example", ["mx.example.test; dkim=pass header.i=@bank.example"])
    assert not dkim.has_passing_dkim(m, ())


def test_authserv_with_version_and_case():
    m = _msg("noreply@bank.example", ["MX.Example.Test 1; dkim=pass header.d=bank.example"])
    assert dkim.has_passing_dkim(m, TRUSTED)


def test_dkim_pass_word_prefix_is_not_a_pass():
    m = _msg("noreply@bank.example", ["mx.example.test; dkim=passed header.d=bank.example"])
    assert not dkim.has_passing_dkim(m, TRUSTED)


def test_bare_top_level_signing_domain_is_never_aligned():
    m = _msg("noreply@bank.example", ["mx.example.test; dkim=pass header.d=example"])
    assert not dkim.has_passing_dkim(m, TRUSTED)


def test_aligned_subdomain_signature():
    m = _msg("noreply@bank.example", ["mx.example.test; dkim=pass header.d=mail.bank.example"])
    assert dkim.has_passing_dkim(m, TRUSTED)


def test_two_from_headers_are_ambiguous():
    raw = (
        "Authentication-Results: mx.example.test; dkim=pass header.d=bank.example\n"
        "From: noreply@bank.example\nFrom: evil@evil.example\nSubject: x\n\nbody"
    )
    m = email.message_from_string(raw)
    assert dkim.from_address(m) is None
    assert not dkim.has_passing_dkim(m, TRUSTED)
    assert not dkim.sender_matches(m, ["bank.example"])


def test_two_addresses_in_one_from_are_ambiguous():
    m = _msg("a@bank.example, evil@evil.example", ["mx.example.test; dkim=pass header.d=bank.example"])
    assert dkim.from_address(m) is None


def test_display_name_cannot_fake_the_address():
    m = _msg('"noreply@bank.example" <evil@evil.example>', [])
    assert dkim.from_address(m) == "evil@evil.example"
    assert not dkim.sender_matches(m, ["noreply@bank.example"])


def test_sender_must_match_configured_filter():
    assert dkim.sender_matches(_msg("N <noreply@bank.example>", []), ["noreply@bank.example"])
    assert not dkim.sender_matches(_msg("noreply@bank.example.evil.example", []), ["noreply@bank.example"])
    assert dkim.sender_matches(_msg("x@bank.example", []), ["bank.example"])
    assert dkim.sender_matches(_msg("x@bank.example", []), ["@Bank.Example"])
    assert not dkim.sender_matches(_msg("x@notbank.example", []), ["bank.example"])
    assert not dkim.sender_matches(_msg("x@sub.bank.example", []), ["bank.example"])


def test_authentication_failure_reasons():
    ok = _msg("noreply@bank.example", ["mx.example.test; dkim=pass header.d=bank.example"])
    assert dkim.authentication_failure(ok, ["noreply@bank.example"], TRUSTED) is None
    assert dkim.authentication_failure(ok, ["other@bank.example"], TRUSTED) == "sender"
    forged = _msg("noreply@bank.example", ["mx.example.test; spf=pass"])
    assert dkim.authentication_failure(forged, ["noreply@bank.example"], TRUSTED) == "dkim"


@pytest.mark.parametrize(
    "bad",
    ['a@b.ch" OR ALL', "a@b.ch\r\nA1 DELETE INBOX", "a\\b", "a\x00b", "", "a b@c.ch", "a@b.ch)", "é@b.ch"],
)
def test_sender_filter_rejects_dangerous_values(bad):
    assert not dkim.sender_is_safe(bad)


@pytest.mark.parametrize(
    "good", ["noreply@bank.example", "bank.example", "@bank.example", "a.b+c@x-y.example"]
)
def test_sender_filter_accepts_normal_values(good):
    assert dkim.sender_is_safe(good)


def test_default_authserv_only_for_known_provider():
    assert dkim.default_authserv("imap.gmail.com") == ("mx.google.com",)
    assert dkim.default_authserv("imap.other.example") == ()


def test_parse_authserv_drops_invalid_entries():
    assert dkim.parse_authserv("MX.One.test, two.test ,bad host,") == ("mx.one.test", "two.test")
