"""Cash reserve endpoints: the figure, the editable target, and that targets are per user."""

from __future__ import annotations

URL = "/api/dashboard/reserve"


async def test_new_user_has_the_default_target_and_no_figure(auth_client):
    r = (await auth_client.get(URL)).json()
    assert r["target_months"] == 3 and r["months"] is None and r["state"] == "unknown"


async def test_the_target_can_be_changed_and_is_kept(auth_client):
    resp = await auth_client.put(URL, json={"target_months": 6})
    assert resp.status_code == 200 and resp.json()["target_months"] == 6
    assert (await auth_client.get(URL)).json()["target_months"] == 6


async def test_a_bad_target_is_refused(auth_client):
    for bad in (0, -2, 500):
        assert (await auth_client.put(URL, json={"target_months": bad})).status_code == 422


async def test_the_target_of_one_user_is_not_seen_by_another(db, auth_client, user):
    await auth_client.put(URL, json={"target_months": 9})
    from app.services import reserve

    other = await user()
    assert await reserve.get_target(db, other.id) == 3
