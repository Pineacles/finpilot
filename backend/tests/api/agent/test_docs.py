"""The agent reference is generated from the live routes: a route missing from it fails here."""

from __future__ import annotations

from app.main import app
from app.services import docs_service


def live_routes() -> set[tuple[str, str]]:
    return {
        (m, r.path)
        for r in docs_service.effective_routes(app)
        if docs_service.is_agent_path(r.path)
        for m in (r.methods or ())
        if m != "HEAD"
    }


async def test_docs_list_every_live_route_with_its_scope(agent_client):
    client = await agent_client("read")
    resp = await client.get("/api/agent/docs")
    assert resp.status_code == 200
    doc = resp.json()
    documented = {(o["method"], o["path"]) for o in doc["routes"]}
    assert documented == live_routes()  # nothing missing, nothing invented
    assert {o["scope"] for o in doc["routes"]} == {"read", "write"}
    for op in doc["routes"]:
        assert op["summary"] and op["description"], (op["method"], op["path"])
        assert op["response"]["schema"] is not None or op["method"] == "DELETE", op["path"]


async def test_docs_carry_the_semantics_an_assistant_needs(agent_client):
    doc = (await (await agent_client("read")).get("/api/agent/docs")).json()
    semantics = doc["semantics"]
    assert "negative is money out" in semantics["sign_convention"]
    assert set(semantics["status"]) == {"pending", "booked", "void"}
    assert "amount_estimated" in semantics["estimated"]
    assert "NOT spending" in semantics["kind"]["settlement"]
    assert "resolve" in semantics["review"]["how_to_resolve"]
    assert doc["limits"]["page_size_max"] == 200 and doc["limits"]["bulk_ids_max"] == 100
    assert doc["limits"]["rate_limit_write_per_minute_per_key"] > 0
    assert semantics["cannot_reach"]


async def test_docs_describe_parameters_and_response_shapes(agent_client):
    doc = (await (await agent_client("read")).get("/api/agent/docs")).json()
    listing = next(o for o in doc["routes"] if (o["method"], o["path"]) == ("GET", "/api/agent/transactions"))
    names = {p["name"] for p in listing["parameters"]}
    assert {"from_date", "to_date", "category_id", "limit", "offset", "counted", "direction"} <= names
    assert listing["response_model"] == "Page_TransactionResponse_"
    assert "Page_TransactionResponse_" in doc["schemas"]
    patch = next(
        o for o in doc["routes"] if o["method"] == "PATCH" and o["path"].endswith("{transaction_id}")
    )
    assert patch["scope"] == "write" and patch["request_body"]["schema"]


async def test_docs_need_a_key_or_a_session(client, agent_client, auth_client):
    assert (await client.get("/api/agent/docs")).status_code == 401
    assert (await (await agent_client("ingest")).get("/api/agent/docs")).status_code == 403
    assert (await client.get("/api/docs/agent/json")).status_code == 401
    assert (await auth_client.get("/api/docs/agent/json")).status_code == 200
    assert (await (await agent_client("read")).get("/api/docs/agent")).status_code == 200


async def test_markdown_and_summary_views_list_every_route(auth_client):
    markdown = (await auth_client.get("/api/docs/agent")).text
    summary = (await auth_client.get("/api/docs/agent/summary")).json()
    blob = "\n".join(summary["routes"])
    for method, path in live_routes():
        assert f"{method} {path}" in markdown and f"{method} {path}" in blob


def test_every_route_has_a_summary_and_an_explicit_scope():
    for route in docs_service.agent_routes(app):
        assert route.summary, route.path
        assert docs_service._scope_of(route) in ("read", "write"), route.path
