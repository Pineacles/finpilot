"""Loan scenario endpoints: calculation from the owner's own figures, saving, user scoping."""

from __future__ import annotations

from app.models.planning import LoanScenario

BODY = {
    "name": "Kia Stinger", "price": 60000, "down_payment": 10000, "interest_pct": 5, "term_months": 60,
    "insurance_monthly": 150, "fuel_monthly": 200, "tax_yearly": 600, "maintenance_monthly": 100,
    "net_salary_monthly": 8000, "spending_monthly": 5000,
}  # fmt: skip
URL = "/api/dashboard/loans"


async def test_calc_returns_the_figures_and_the_credit_check(auth_client):
    resp = await auth_client.post(f"{URL}/calc", json=BODY)
    assert resp.status_code == 200, resp.text
    r = resp.json()
    assert r["financed"] == 50000 and r["running_monthly"] == 500
    assert r["needed_capacity"] == 1388.89 and r["credit_check_passes"] is True
    assert r["net_salary"] == 8000 and r["spending"] == 5000


async def test_calc_rejects_a_down_payment_above_the_price(auth_client):
    resp = await auth_client.post(f"{URL}/calc", json={**BODY, "down_payment": 70000})
    assert resp.status_code == 422


async def test_baseline_of_a_new_user_is_zero(auth_client):
    resp = await auth_client.get(f"{URL}/baseline")
    assert resp.status_code == 200
    assert resp.json() == {"net_salary": 0, "spending": 0, "cash": 0, "months": 1}


async def test_save_list_update_delete(auth_client):
    created = await auth_client.post(URL, json=BODY)
    assert created.status_code == 200, created.text
    sid = created.json()["id"]
    assert created.json()["result"]["instalment"] > 0

    listed = (await auth_client.get(URL)).json()
    assert [s["name"] for s in listed] == ["Kia Stinger"]

    changed = await auth_client.put(f"{URL}/{sid}", json={**BODY, "name": "Stinger GT", "term_months": 48})
    assert changed.status_code == 200 and changed.json()["term_months"] == 48

    assert (await auth_client.delete(f"{URL}/{sid}")).status_code == 204
    assert (await auth_client.get(URL)).json() == []


async def test_another_user_cannot_read_change_or_delete_a_scenario(db, auth_client, user):
    other = await user()
    row = LoanScenario(user_id=other.id, name="Theirs", price=1000, term_months=12, interest_pct=0)
    db.add(row)
    await db.flush()

    assert (await auth_client.get(URL)).json() == []
    assert (await auth_client.put(f"{URL}/{row.id}", json=BODY)).status_code == 404
    assert (await auth_client.delete(f"{URL}/{row.id}")).status_code == 404
    await db.refresh(row)
    assert row.name == "Theirs"
