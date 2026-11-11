"""B.3 / B.4: scoring and one-to-one assignment, pure."""

from __future__ import annotations

import random
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from datetime import date as Day
from decimal import Decimal
from uuid import UUID

import pytest

from app.connectors.base import MatchPolicy
from app.ingest.matching import (
    Assignment,
    EventSubject,
    EventView,
    MatchStatus,
    PendingView,
    Rejection,
    assign,
    candidate_date_range,
    evaluate,
    is_second_channel,
    merchant_score,
    pick_second_channel,
    score,
)
from app.ingest.normalize import NormalizedLine

BANK = MatchPolicy(window_before_days=6, window_after_days=1)
CARD = MatchPolicy(
    window_before_days=3,
    window_after_days=1,
    amount_tolerance_abs=Decimal("2.00"),
    amount_tolerance_pct=Decimal(5),
    match_on_original_amount=True,
    pending_ttl_days=40,
    merchant_required_for_tolerance=True,
)
D0 = Day(2026, 3, 10)
T0 = datetime(2026, 3, 10, 12, 0, tzinfo=UTC)


def uid(n: int) -> UUID:
    return UUID(int=n)


def pend(n: int, **kw: object) -> PendingView:
    base: dict[str, object] = {
        "id": uid(n),
        "created_at": T0 + timedelta(minutes=n),
        "date": D0,
        "amount": Decimal("-20.00"),
        "currency": "CHF",
    }
    base.update(kw)
    return PendingView(**base)  # type: ignore[arg-type]


def line(i: int = 0, **kw: object) -> NormalizedLine:
    base: dict[str, object] = {
        "index": i,
        "external_ref": None,
        "dedup_key": None,
        "date": D0,
        "booking_date": D0,
        "value_date": D0,
        "amount": Decimal("-20.00"),
        "currency": "CHF",
        "original_amount": None,
        "original_currency": None,
        "description": "d",
        "merchant_raw": None,
        "counterparty_name": None,
        "counterparty_iban": None,
        "card_last4": None,
        "bank_tx_code": None,
        "hint_kind": None,
        "state": None,
    }
    base.update(kw)
    return NormalizedLine(**base)  # type: ignore[arg-type]


def test_exact_amount_same_day_matches() -> None:
    result = score(pend(1), line(), BANK)
    assert result is not None
    assert result.amount_exact
    assert result.day_delta == 0
    # 0.5 * 1 + 0.3 * 1 + 0.2 * 0.5 (no merchant: neutral)
    assert result.value == Decimal("0.900000")
    out = assign([pend(1)], [line()], BANK)
    assert [(m.pending_id, m.line_index, m.status) for m in out.matches] == [(uid(1), 0, MatchStatus.MATCHED)]


def test_outside_window_no_match() -> None:
    assert score(pend(1), line(date=D0 + timedelta(days=6)), BANK) is not None
    assert evaluate(pend(1), line(date=D0 + timedelta(days=7)), BANK) is Rejection.OUTSIDE_WINDOW
    assert score(pend(1), line(date=D0 - timedelta(days=1)), BANK) is not None
    assert evaluate(pend(1), line(date=D0 - timedelta(days=2)), BANK) is Rejection.OUTSIDE_WINDOW
    out = assign([pend(1)], [line(date=D0 + timedelta(days=7))], BANK)
    assert out.matches == ()
    assert out.unmatched_lines[0].status is MatchStatus.NO_MATCH
    assert out.unmatched_lines[0].reasons == ("outside_window",)
    assert out.unmatched_pending == (uid(1),)


def test_date_score_uses_window_of_the_side() -> None:
    result = score(pend(1), line(date=D0 + timedelta(days=3)), BANK)
    assert result is not None
    assert result.date_score == Decimal("0.571429")  # 1 - 3 / 7
    early = score(pend(1), line(date=D0 - timedelta(days=1)), BANK)
    assert early is not None
    assert early.date_score == Decimal("0.500000")  # 1 - 1 / 2


def test_bank_policy_has_no_amount_tolerance() -> None:
    assert evaluate(pend(1), line(amount=Decimal("-20.01")), BANK) is Rejection.AMOUNT_OUTSIDE_TOLERANCE


def test_card_tolerance_requires_merchant() -> None:
    p = pend(1, merchant_raw="Example Gas Station")
    tip = line(amount=Decimal("-21.50"), merchant_raw="EXAMPLE GAS STATION 4711")
    result = score(p, tip, CARD)
    assert result is not None
    assert not result.amount_exact
    assert result.amount_score == Decimal("0.250000")  # 1 - 1.50 / 2.00
    # different merchant: rejected
    other = line(amount=Decimal("-21.50"), merchant_raw="Totally Different Shop")
    assert evaluate(p, other, CARD) is Rejection.MERCHANT_BELOW_THRESHOLD
    # no merchant on one side: neutral 0.5 is below the threshold, rejected
    assert evaluate(p, line(amount=Decimal("-21.50")), CARD) is Rejection.MERCHANT_BELOW_THRESHOLD
    # exact amount never needs a merchant
    assert score(p, line(), CARD) is not None
    # beyond tolerance
    assert evaluate(p, replace(tip, amount=Decimal("-23.00")), CARD) is Rejection.AMOUNT_OUTSIDE_TOLERANCE


def test_percent_tolerance_scales_with_amount() -> None:
    p = pend(1, amount=Decimal("-400.00"), merchant_raw="Hotel Example")
    ok = line(amount=Decimal("-419.00"), merchant_raw="Hotel Example")  # 19 <= 5 % of 419
    assert score(p, ok, CARD) is not None
    bad = line(amount=Decimal("-425.00"), merchant_raw="Hotel Example")  # 25 > 21.25
    assert evaluate(p, bad, CARD) is Rejection.AMOUNT_OUTSIDE_TOLERANCE


def test_foreign_amount_matches_original() -> None:
    p = pend(1, amount=Decimal("-9.00"), original_amount=Decimal("-10.00"), original_currency="EUR")
    ln = line(amount=Decimal("-9.31"), original_amount=Decimal("-10.00"), original_currency="EUR")
    result = score(p, ln, CARD)
    assert result is not None
    assert result.amount_basis == "original"
    assert result.amount_exact
    assert result.amount_score == Decimal(1)
    # the policy must allow it (bank policy: no)
    assert score(p, ln, BANK) is None
    # different original amounts and no merchant: falls back to account amounts and fails
    ln2 = replace(ln, original_amount=Decimal("-11.00"), amount=Decimal("-12.00"))
    assert score(p, ln2, CARD) is None
    # one side without original data: account amount rules apply
    assert score(replace(p, original_amount=None, original_currency=None), ln, CARD) is None


def test_original_amount_match_is_not_flagged_as_amount_changed() -> None:
    p = pend(1, amount=Decimal("-9.00"), original_amount=Decimal("-10.00"), original_currency="EUR")
    ln = line(amount=Decimal("-9.60"), original_amount=Decimal("-10.00"), original_currency="EUR")
    (m,) = assign([p], [ln], CARD).matches
    assert m.review_reason is None
    assert m.amount_difference == Decimal("-0.60")


def test_two_identical_payments_pair_one_to_one() -> None:
    out = assign([pend(1), pend(2)], [line(0), line(1)], BANK)
    assert len(out.matches) == 2
    assert {m.pending_id for m in out.matches} == {uid(1), uid(2)}
    assert {m.line_index for m in out.matches} == {0, 1}
    # oldest pending takes the lowest line index
    assert [(m.line_index, m.pending_id) for m in out.matches] == [(0, uid(1)), (1, uid(2))]
    assert all(m.status is MatchStatus.MATCHED for m in out.matches)
    # one pending, two identical lines: one matches, the other has a reason
    one = assign([pend(1)], [line(0), line(1)], BANK)
    assert len(one.matches) == 1
    assert one.unmatched_lines[0].line_index == 1
    assert one.unmatched_lines[0].reasons == ("candidates_taken",)


def test_no_pending_gives_no_candidates_reason() -> None:
    out = assign([], [line()], BANK)
    assert out.unmatched_lines[0].reasons == ("no_candidates",)


def test_closer_date_wins_over_older_pending() -> None:
    near = pend(2, date=D0)
    far = pend(1, date=D0 - timedelta(days=4))
    (m,) = assign([far, near], [line()], BANK).matches
    assert m.pending_id == near.id


def test_ambiguous_with_user_edits_flags_review() -> None:
    plain = pend(1)
    edited = pend(2, category_source="user")
    (m,) = assign([plain, edited], [line()], BANK).matches
    assert m.pending_id == plain.id  # ordering: older created_at
    assert m.status is MatchStatus.AMBIGUOUS
    assert m.review_reason == "ambiguous_match"
    assert [c.pending_id for c in m.competitors] == [edited.id]
    assert "competing_pair_within_band" in m.reasons
    # a different merchant is also a visible difference
    with_merchant = pend(3, merchant_raw="Some Shop")
    (m2,) = assign([plain, with_merchant], [line()], BANK).matches
    assert m2.status is MatchStatus.AMBIGUOUS
    # notes a person wrote count as edits
    (m3,) = assign([plain, pend(4, notes="lunch", notes_source="user")], [line()], BANK).matches
    assert m3.status is MatchStatus.AMBIGUOUS
    # notes an automatic source wrote do not: the rows stay interchangeable
    (m4,) = assign(
        [plain, pend(5, notes="Email notification", notes_source="system")], [line()], BANK
    ).matches
    assert m4.status is MatchStatus.MATCHED
    (m5,) = assign([plain, pend(6, notes="no provenance")], [line()], BANK).matches
    assert m5.status is MatchStatus.MATCHED


def test_interchangeable_ambiguity_not_flagged() -> None:
    (m,) = assign([pend(1), pend(2)], [line()], BANK).matches
    assert m.status is MatchStatus.MATCHED
    assert m.review_reason is None
    assert m.competitors == ()
    # two identical lines competing for one pending row are interchangeable too
    (m2,) = assign([pend(1)], [line(0), line(1)], BANK).matches
    assert m2.status is MatchStatus.MATCHED


def test_competing_lines_with_visible_difference_flag_review() -> None:
    a = line(0, description="alpha")
    b = line(1, description="beta")
    (m,) = assign([pend(1)], [a, b], BANK).matches
    assert m.status is MatchStatus.AMBIGUOUS
    assert m.line_index == 0


def test_score_gap_beyond_band_is_not_ambiguous() -> None:
    near = pend(1, category_source="user")
    far = pend(2, category_source="user", date=D0 - timedelta(days=5))  # score much lower
    (m,) = assign([near, far], [line()], BANK).matches
    assert m.pending_id == near.id
    assert m.status is MatchStatus.MATCHED


def test_sign_mismatch_never_matches() -> None:
    refund = line(amount=Decimal("20.00"))
    assert evaluate(pend(1), refund, BANK) is Rejection.SIGN_MISMATCH
    assert evaluate(pend(1), refund, CARD) is Rejection.SIGN_MISMATCH
    assert assign([pend(1)], [refund], BANK).matches == ()


def test_currency_mismatch_never_matches() -> None:
    assert evaluate(pend(1), line(currency="EUR"), BANK) is Rejection.CURRENCY_MISMATCH
    assert evaluate(pend(1), line(currency="EUR"), CARD) is Rejection.CURRENCY_MISMATCH


def test_card_last4_must_agree_when_both_present() -> None:
    assert evaluate(pend(1, card_last4="1111"), line(card_last4="2222"), BANK) is Rejection.CARD_MISMATCH
    assert score(pend(1, card_last4="1111"), line(card_last4="1111"), BANK) is not None
    assert score(pend(1, card_last4="1111"), line(), BANK) is not None


def test_revived_void_row_is_penalised() -> None:
    live = score(pend(1), line(), BANK)
    old = score(pend(1, status="void"), line(), BANK)
    assert live is not None
    assert old is not None
    assert old.revived
    assert live.value - old.value == Decimal("0.100000")
    # a live pending row beats the void one
    (m,) = assign([pend(1, status="void"), pend(2)], [line()], BANK).matches
    assert m.pending_id == uid(2)


def test_merchant_score_and_neutral() -> None:
    assert merchant_score("SumUp *Cafe Example", "cafe example") == Decimal(1)
    assert merchant_score(None, "x") == Decimal("0.5")
    assert merchant_score("abc", "") == Decimal("0.5")
    assert merchant_score("Coop", "Migros") < Decimal("0.5")


def test_candidate_date_range() -> None:
    assert candidate_date_range([], BANK) is None
    lines = [line(0, date=D0), line(1, date=D0 + timedelta(days=10))]
    assert candidate_date_range(lines, BANK) == (D0 - timedelta(days=6), D0 + timedelta(days=11))


def test_duplicate_ids_or_indexes_are_rejected() -> None:
    with pytest.raises(ValueError):
        assign([pend(1), pend(1)], [line()], BANK)
    with pytest.raises(ValueError):
        assign([pend(1)], [line(0), line(0)], BANK)


def test_policy_validation() -> None:
    with pytest.raises(ValueError):
        MatchPolicy(window_before_days=-1, window_after_days=0)
    with pytest.raises(ValueError):
        MatchPolicy(window_before_days=1, window_after_days=0, amount_tolerance_abs=Decimal("-1"))


# --------------------------------------------------------------------------- B.4


def test_event_subject_matches_booked_row() -> None:
    booked = pend(1, date=D0, merchant_raw="Cafe Example", status="booked")
    subject = EventSubject(date=D0, amount=Decimal("-20.00"), currency="CHF", merchant_raw="Cafe Example")
    (m,) = assign([booked], [subject], CARD).matches
    assert m.pending_id == booked.id


def test_second_channel() -> None:
    existing = pend(1, source="viseca_push", merchant_raw="Cafe Example", created_at=T0)
    event = EventView(
        source="viseca_mail",
        event_at=T0 + timedelta(minutes=29),
        amount=Decimal("-20.00"),
        currency="CHF",
        merchant_raw="CAFE EXAMPLE",
    )
    assert is_second_channel(existing, event)
    assert not is_second_channel(existing, replace(event, source="viseca_push"))
    assert not is_second_channel(existing, replace(event, event_at=T0 + timedelta(minutes=31)))
    assert not is_second_channel(existing, replace(event, amount=Decimal("-20.01")))
    assert not is_second_channel(existing, replace(event, merchant_raw="Different Place"))
    assert is_second_channel(existing, replace(event, merchant_raw=None))
    assert is_second_channel(replace(existing, merchant_raw=None), event)


def test_pick_second_channel_is_order_independent() -> None:
    event = EventView("viseca_mail", T0, Decimal("-20.00"), "CHF")
    near = pend(2, source="viseca_push", created_at=T0 + timedelta(minutes=1))
    far = pend(1, source="viseca_push", created_at=T0 + timedelta(minutes=10))
    assert pick_second_channel([far, near], event) == near
    assert pick_second_channel([near, far], event) == near
    assert pick_second_channel([], event) is None


# --------------------------------------------------------------------------- properties


def _random_case(rng: random.Random) -> tuple[list[PendingView], list[NormalizedLine]]:
    merchants = [None, None, "Cafe Example", "Shop Sample", "Gas Test"]
    amounts = [Decimal("-20.00"), Decimal("-20.00"), Decimal("-35.50"), Decimal("12.00"), Decimal("-21.00")]
    pendings = [
        pend(
            n + 1,
            date=D0 + timedelta(days=rng.randint(-2, 3)),
            amount=rng.choice(amounts),
            currency=rng.choice(["CHF", "CHF", "CHF", "EUR"]),
            merchant_raw=rng.choice(merchants),
            category_source=rng.choice([None, None, "user"]),
            card_last4=rng.choice([None, "1111", "2222"]),
            created_at=T0 + timedelta(minutes=rng.randint(0, 5)),
        )
        for n in range(rng.randint(0, 9))
    ]
    lines = [
        line(
            i,
            date=D0 + timedelta(days=rng.randint(-1, 6)),
            amount=rng.choice(amounts),
            currency=rng.choice(["CHF", "CHF", "CHF", "EUR"]),
            merchant_raw=rng.choice(merchants),
            card_last4=rng.choice([None, "1111", "2222"]),
            description=rng.choice(["a", "b"]),
        )
        for i in range(rng.randint(0, 9))
    ]
    return pendings, lines


def _check_invariants(
    result: Assignment, pendings: list[PendingView], lines: list[NormalizedLine], policy: MatchPolicy
) -> None:
    by_pending = {p.id: p for p in pendings}
    by_line = {x.index: x for x in lines}
    assert len({m.pending_id for m in result.matches}) == len(result.matches)
    assert len({m.line_index for m in result.matches}) == len(result.matches)
    for m in result.matches:
        p, ln = by_pending[m.pending_id], by_line[m.line_index]
        assert score(p, ln, policy) is not None
        assert p.currency == ln.currency
        assert (p.amount > 0) == (ln.amount > 0)
    assert result.matched_total == sum((by_line[m.line_index].amount for m in result.matches), Decimal(0))
    matched_lines = {m.line_index for m in result.matches}
    assert matched_lines | {u.line_index for u in result.unmatched_lines} == set(by_line)
    assert not matched_lines & {u.line_index for u in result.unmatched_lines}
    assert set(result.unmatched_pending) == set(by_pending) - {m.pending_id for m in result.matches}


@pytest.mark.parametrize("policy", [BANK, CARD], ids=["bank", "card"])
def test_random_assignments_hold_invariants(policy: MatchPolicy) -> None:
    rng = random.Random(20260311)  # noqa: S311
    for _ in range(150):
        pendings, lines = _random_case(rng)
        _check_invariants(assign(pendings, lines, policy), pendings, lines, policy)


@pytest.mark.parametrize("policy", [BANK, CARD], ids=["bank", "card"])
def test_assignment_is_deterministic(policy: MatchPolicy) -> None:
    rng = random.Random(99)  # noqa: S311
    for _ in range(25):
        pendings, lines = _random_case(rng)
        reference = assign(pendings, lines, policy)
        for _ in range(100):
            rng.shuffle(pendings)
            rng.shuffle(lines)
            assert assign(pendings, lines, policy) == reference


def test_assignment_is_deterministic_for_identical_candidates() -> None:
    pendings = [pend(n, created_at=T0) for n in range(1, 7)]
    lines = [line(i) for i in range(6)]
    reference = assign(pendings, lines, BANK)
    rng = random.Random(5)  # noqa: S311
    for _ in range(100):
        rng.shuffle(pendings)
        rng.shuffle(lines)
        assert assign(pendings, lines, BANK) == reference
    assert [m.pending_id for m in reference.matches] == [uid(n) for n in range(1, 7)]


def test_sign_and_currency_never_match_random() -> None:
    rng = random.Random(3)  # noqa: S311
    for _ in range(300):
        amount = Decimal(rng.randint(1, 500)) / 10
        p = pend(1, amount=-amount)
        assert score(p, line(amount=amount), CARD) is None
        assert score(p, line(amount=-amount, currency="USD"), CARD) is None
        assert score(p, line(amount=Decimal(0)), CARD) is None


def test_match_policy_is_defined_once():
    """The connector contract owns `MatchPolicy`; the matcher imports it (percent units, 0..100 similarity)."""
    from app.connectors import base
    from app.ingest import matching

    assert matching.MatchPolicy is base.MatchPolicy
    assert base.CARD_POLICY.amount_tolerance_pct == Decimal(5)
    assert matching.tolerance_for(base.CARD_POLICY, Decimal("-100"), Decimal("-100")) == Decimal("5.00")
    assert matching.tolerance_for(base.CARD_POLICY, Decimal("-10"), Decimal("-10")) == Decimal("2.00")
    assert matching.merchant_threshold(base.CARD_POLICY) == Decimal("0.80")
