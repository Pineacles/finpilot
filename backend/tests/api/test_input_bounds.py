"""Every integer query/path parameter has a maximum and every list (query or JSON body) a maximum
length, so huge values answer 422 and never reach the database (where they would be a 500).
Strings are bounded globally: the path and query string are capped by the body-limit middleware
(see tests/core/test_body_limit.py) and JSON bodies by the 64 KB cap."""

from __future__ import annotations

from typing import Any

from app.main import create_app

# Reviewed exceptions: "METHOD path name" with the reason. Keep this short.
INT_ALLOWLIST: dict[str, str] = {}
LIST_ALLOWLIST: dict[str, str] = {}


def resolve(schema: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in schema:
        node: Any = spec
        for part in schema["$ref"].lstrip("#/").split("/"):
            node = node[part]
        schema = node
    return schema


def variants(schema: dict[str, Any], spec: dict[str, Any]) -> list[dict[str, Any]]:
    schema = resolve(schema, spec)
    for key in ("anyOf", "oneOf"):
        if key in schema:
            return [v for s in schema[key] for v in variants(s, spec) if v.get("type") != "null"]
    return [schema]


def int_unbounded(schema: dict[str, Any], spec: dict[str, Any]) -> bool:
    return any(
        v.get("type") == "integer" and not ("maximum" in v or "exclusiveMaximum" in v)
        for v in variants(schema, spec)
    )


def check_body(
    name: str, schema: dict[str, Any], spec: dict[str, Any], problems: list[str], seen: set[str]
) -> None:
    for v in variants(schema, spec):
        ref = schema.get("$ref") or ""
        if ref in seen:
            continue
        if ref:
            seen.add(ref)
        if v.get("type") == "array":
            if "maxItems" not in v and name not in LIST_ALLOWLIST:
                problems.append(f"list without maxItems: {name}")
            check_body(f"{name}[]", v.get("items", {}), spec, problems, seen)
        elif v.get("type") == "integer":
            if not ("maximum" in v or "exclusiveMaximum" in v) and name not in INT_ALLOWLIST:
                problems.append(f"integer without maximum: {name}")
        elif v.get("type") == "object" or "properties" in v:
            for prop, sub in v.get("properties", {}).items():
                check_body(f"{name}.{prop}", sub, spec, problems, seen)
            extra = v.get("additionalProperties")
            if isinstance(extra, dict):
                check_body(f"{name}{{}}", extra, spec, problems, seen)
        seen.discard(ref)


def test_every_numeric_query_parameter_and_body_field_is_bounded():
    spec = create_app("development").openapi()
    problems: list[str] = []
    for path, ops in spec["paths"].items():
        if not path.startswith("/api/"):
            continue
        for method, op in ops.items():
            if method not in {"get", "post", "put", "patch", "delete"}:
                continue
            for param in op.get("parameters", []):
                if param["in"] not in {"query", "path"}:
                    continue
                key = f"{method.upper()} {path} {param['name']}"
                schema = param.get("schema", {})
                if int_unbounded(schema, spec) and key not in INT_ALLOWLIST:
                    problems.append(f"integer parameter without maximum: {key}")
                for v in variants(schema, spec):
                    if v.get("type") == "array" and "maxItems" not in v and key not in LIST_ALLOWLIST:
                        problems.append(f"list parameter without maxItems: {key}")

            content = op.get("requestBody", {}).get("content", {})
            for media, body in content.items():
                if media != "application/json":
                    continue
                check_body(f"{method.upper()} {path} body", body.get("schema", {}), spec, problems, set())
    assert not problems, "\n".join(sorted(set(problems)))


import pytest


@pytest.mark.parametrize(
    "path",
    [
        "/api/dashboard/stats/yearly?year=99999999999999999999",
        "/api/dashboard/stats/monthly?year=2026&month=99999999999",
        "/api/dashboard/transactions?offset=99999999999999999999",
        "/api/dashboard/transactions?limit=99999999999",
        "/api/dashboard/portfolio/history?days=99999999999",
        "/api/dashboard/portfolio/trades?limit=99999999999",
        "/api/dashboard/cashflow?months=99999999999",
        "/api/agent-keys/activity?offset=99999999999",
        "/api/imports?offset=99999999999",
    ],
)
async def test_huge_numbers_answer_422_not_500(auth_client, path):
    assert (await auth_client.get(path)).status_code == 422


async def test_huge_id_lists_answer_422(auth_client):
    ids = ["x"] * 1001
    assert (
        await auth_client.post("/api/dashboard/transactions/bulk-delete", json={"transaction_ids": ids})
    ).status_code == 422
    assert (
        await auth_client.post(
            "/api/dashboard/categorize/bulk-manual", json={"transaction_ids": ids, "category_id": "c"}
        )
    ).status_code == 422
