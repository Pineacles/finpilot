"""The merchant-rule form: preview of its patterns, and the refusal of a payment channel."""

from __future__ import annotations

from tests.api.agent import helpers


async def test_preview_counts_by_who_set_the_category_and_flags_a_channel(db, auth_client):
    uid = auth_client.user.id
    bank = await helpers.account(db, uid)
    cat = await helpers.category(db, uid, "Fun")
    await helpers.txn(
        db, uid, bank, "-5", merchant="Swisslos", description="Swisslos Lotto", counterparty_name="Swisslos"
    )
    await helpers.txn(db, uid, bank, "-5", merchant="Swisslos", description="Swisslos Lotto", counterparty_name="Swisslos",
                      category_id=cat.id, category_source="user")  # fmt: skip
    await helpers.txn(
        db, uid, bank, "-5", merchant="Pizza", description="TWINT Pizza Roma", counterparty_name="Pizza Roma"
    )
    r = await auth_client.post("/api/dashboard/merchants/preview", json={"patterns": "swisslos|twint"})
    assert r.status_code == 200, r.text
    swiss, twint = r.json()["items"]
    assert (swiss["matched"], swiss["uncategorized"], swiss["hand_set"], swiss["receiver_count"]) == (
        2,
        1,
        1,
        1,
    )
    assert swiss["allowed"] is True and swiss["receivers"] == ["Swisslos"]
    assert twint["allowed"] is False and twint["problems"] and twint["matched"] == 0


async def test_preview_changes_nothing_and_checks_the_category_owner(db, auth_client):
    r = await auth_client.post(
        "/api/dashboard/merchants/preview",
        json={"patterns": "swisslos", "default_category_id": "00000000-0000-4000-8000-0000000000ff"},
    )
    assert r.status_code == 404
