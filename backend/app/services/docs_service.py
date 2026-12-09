"""The agent API reference, generated FROM the live routes so it cannot go stale.

`build(app)` introspects every route under `/api/agent` (method, path, scope, parameters, request
body, response shape, summary and description from the docstring) and adds the published limits and
a short hand-written `SEMANTICS` section: what an assistant must know that no route signature says
(sign convention, pending/booked/estimated, settlements are not spending, how review items are
resolved). `render_json`, `render_markdown` and `render_summary` are views of that one document;
`tests/api/agent/test_docs.py` fails when a route is missing from it.
"""

from __future__ import annotations

import inspect
from typing import Any

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
from fastapi.routing import APIRoute

from app.services.agent import limits

AGENT_PREFIX = "/api/agent"

SEMANTICS: dict[str, Any] = {
    "sign_convention": (
        "Amounts are signed from the account's point of view: negative is money out (a purchase, a "
        "payment), positive is money in (income, a refund, a credit). Amounts are exact decimals "
        "(JSON numbers with 2 decimals; 0 or 3 for some currencies) and every object that has an amount "
        "has its `currency` next to it. A card's `owed` is minus its available balance."
    ),
    "status": {
        "pending": (
            "Seen in a live notification, not on a statement yet. It already counts in spending on its "
            "event date and in the available balance. It ends when a statement line matches it "
            "(then it is booked), or when it expires or a balanced statement does not contain it (void)."
        ),
        "booked": "On a statement (or entered by hand). Counts in the booked balance and in spending.",
        "void": (
            "Never counts anywhere. An expired or contradicted pending row, or a row deleted with the "
            "soft delete (`void_reason=deleted_by_user`). Hidden unless `include_void`; restorable."
        ),
    },
    "estimated": (
        "`amount_estimated=true` means the amount is an estimate: a live notification in a foreign "
        "currency converted with a stored rate plus the issuer's markup. The statement line replaces it "
        "with the real amount. Sums report the estimated part separately (`estimated`)."
    ),
    "kind": {
        "regular": "Income or spending. The only kind that counts in totals, budgets and reviews.",
        "settlement": (
            "Paying a card bill: the bank debit and the matching credit on the card. Money moves between "
            "accounts, nothing is spent: settlements are NOT spending (the purchases already were)."
        ),
        "transfer": "Money between the user's own accounts. Not income, not spending.",
        "adjustment": "A correction row. Not income, not spending.",
    },
    "overview": (
        "`GET /overview` is the first call: month spending with its pace against the previous three "
        "months, last year and the budgets (ok, watch, over), what each card owes as booked + pending "
        "(`owed_estimated` is the estimated part of pending), review items by kind, missing statements, a "
        "failing mail connection, the latest transactions, net worth and `complete_through` per account. "
        "Every number carries the filter that lists its rows."
    ),
    "what_counts": (
        "Totals, budgets and reviews use `counted=true` rows: kind `regular`, not void, not in a category "
        "of type `transfer`. Pending rows count on their event date. Refunds on a card reduce spending."
    ),
    "category_source": (
        "Who set a category: rule, merchant, history, classifier, ai, agent or user. A category with "
        "source `user` is never overwritten by an agent unless the call passes `override_user=true`; "
        "agent changes are stored as `agent`, which later imports keep."
    ),
    "review": {
        "how_to_resolve": (
            "`GET /review` lists open items with their `kind` and the `actions` that exist. "
            "`POST /review/{id}/resolve` takes `kind` and `action`. An assistant may: restore a "
            "`deleted_transaction`, `expired_pending` or voided `transaction` (409 when a booked twin "
            "exists unless `confirm_duplicate`); `dismiss` or `swap_match` a `transaction` flagged "
            "possible_duplicate or ambiguous_match; `move_to_booked` an edited voided row; "
            "`assign_account` or `dismiss` a `notification` that is unrouted or unparsed."
        ),
        "user_only": (
            "Accepting a statement difference (`batch`), resolving a card bill mismatch "
            "(`card_statement`), settlement setup, balances, rules that timed out, and the mail "
            "connection are the user's. Tell the user and link the dashboard."
        ),
    },
    "monthly_review": {
        "reproducible": (
            "Every number comes with a `filter` (query parameters for `GET /transactions`) or ids; the "
            "transactions returned add up to the number."
        ),
        "unusual_transactions": (
            "A spending transaction of the month is unusual when it is at least 50 and either "
            "`large_for_category` (at least 3 times the median spend of its category over the previous "
            "12 months, with at least 5 transactions there) or `new_merchant_large` (its merchant has "
            "no spending in the previous 12 months and the amount is at least 200). Largest first, ten at most."
        ),
        "baselines": (
            "Spending is compared with the same month last year and the average of the three previous "
            "months. For the running month the baselines cover the same elapsed days."
        ),
        "silent_feeds": (
            "An account with live notifications that has none for 7 days while a statement delivered "
            "booked rows dated in that window: the feed (phone forwarder or mail) may have stopped."
        ),
    },
    "writes": {
        "audit": (
            "Every write records the agent key (id and name), the entity and the before and after of the "
            "changed fields in the same transaction. `GET /audit?since=` shows them; the user sees them in "
            "the dashboard."
        ),
        "all_or_nothing": "A write that fails changes nothing. Bulk calls take at most the documented number of ids.",
        "soft_delete": "Deleting a transaction voids it (restorable); rules are switched off and hidden (restorable).",
        "undo": (
            "A categorize, a transaction edit (`PATCH /transactions/{id}`), a rule create, change or delete, "
            "a category create, a budget apply, a recurring payment track, change or stop, a goal or milestone create or change and a loan scenario save return an `undo_token`. `POST /undo` with it puts back the exact earlier category and its "
            'source (also "no category"), notes, merchant or rule fields, for the rows still as the change '
            "left them (a category it created is deleted again, but only while no transaction, split, rule, budget "
            "or other category refers to it: otherwise 409 and nothing changes; a recurring payment, goal, milestone or loan scenario created is removed "
            "again, one stopped is recreated with its id, one changed is put back: each only while it still looks as the change left it); a row changed since is refused and reported per row. A token works once, for 24 hours, "
            "for its own user. `category_id: null` clears a category (the user's own choice stays unless "
            "`override_user`)."
        ),
        "preview": (
            "`POST /imports/preview` shows what an import would add, merge into pending rows, skip or flag "
            "for review, and the balance check, for every statement format. It runs the real pipeline in a "
            "transaction that is always rolled back: nothing is stored. It needs a `write` key because it "
            "parses an untrusted file."
        ),
        "idempotency": (
            "Send `Idempotency-Key: <1 to 128 printable characters>` on a write. The same key with the "
            "same request within 24 hours returns the first answer without changing anything; the same "
            "key with another request is 409."
        ),
    },
    "cannot_reach": [
        "settings and secrets (/api/settings)",
        "agent key management (/api/agent-keys)",
        "login, sessions, TOTP and recovery codes (/api/auth)",
        "user lifecycle (command line only)",
        "card settlement configuration (/api/cards/{id}/settlement) and bill resolution",
        "accepting a statement difference (/api/review/batches/{id}/accept-difference)",
        "balance anchors, portfolio trades and positions, watchlist writes, deleting goals and milestones, a goal's manual amount, editing or deleting loan scenarios (budgets: only `/budgets/preview` and `/budgets/apply`; recurring payments, goals, milestones and loan scenarios: only the create, change and stop routes listed)",
        "public portfolio sharing, backup and job control",
    ],
}


def is_agent_path(path: str) -> bool:
    """A path of the agent API (not `/api/agent-keys`, which is key management)."""
    return path.startswith(AGENT_PREFIX + "/")


def effective_routes(app: FastAPI) -> list[Any]:
    """Every route of the app with the prefixes of included routers applied (FastAPI keeps an included
    router as one object; its `effective_route_contexts` are the real routes)."""
    found: list[Any] = []
    for route in app.routes:
        if hasattr(route, "effective_route_contexts"):
            found.extend(route.effective_route_contexts())
        elif isinstance(route, APIRoute):
            found.append(route)
    return found


def _scope_of(route: Any) -> str | None:
    def walk(dependant: Any) -> str | None:
        scope = getattr(dependant.call, "agent_scope", None)  # set by app.api.deps.agent
        if scope:
            return str(scope)
        for sub in dependant.dependencies:
            found = walk(sub)
            if found:
                return found
        return None

    return walk(route.dependant)


def agent_routes(app: FastAPI) -> list[Any]:
    """Every `/api/agent/*` route registered on `app`, sorted by path then method."""
    routes = [r for r in effective_routes(app) if is_agent_path(r.path)]
    return sorted(routes, key=lambda r: (r.path, sorted(r.methods or [])))


def _schema_name(schema: dict[str, Any] | None) -> str | None:
    if not schema:
        return None
    ref = schema.get("$ref")
    if ref:
        return str(ref).rsplit("/", 1)[-1]
    return str(schema.get("title") or schema.get("type") or "") or None


def _success(op: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    responses: dict[str, Any] = op.get("responses") or {}
    for code, response in responses.items():
        if str(code).startswith("2"):
            return str(code), dict(response)
    return "200", {}


def _first_schema(content: dict[str, Any] | None) -> tuple[str | None, dict[str, Any] | None]:
    for media, entry in (content or {}).items():
        return str(media), entry.get("schema")
    return None, None


def _operation(route: Any, method: str, op: dict[str, Any]) -> dict[str, Any]:
    doc = inspect.getdoc(route.endpoint) or ""
    media, body_schema = _first_schema((op.get("requestBody") or {}).get("content"))
    status, ok = _success(op)
    _, shape = _first_schema(ok.get("content"))
    return {
        "method": method.upper(),
        "path": route.path,
        "scope": _scope_of(route),
        "summary": route.summary or (doc.splitlines()[0] if doc else route.name.replace("_", " ")),
        "description": doc,
        "parameters": [
            {
                "name": p["name"],
                "in": p["in"],
                "required": bool(p.get("required")),
                "schema": p.get("schema", {}),
                "description": p.get("description", ""),
            }
            for p in op.get("parameters", [])
        ],
        "request_body": {"media_type": media, "schema": body_schema} if media else None,
        "response": {"status": status, "schema": shape},
        "response_model": _schema_name(shape),
    }


def build(app: FastAPI) -> dict[str, Any]:
    """The whole reference as one JSON-able document."""
    routes = agent_routes(app)
    spec = get_openapi(title="FinPilot agent API", version="1", routes=app.routes)
    by_key = {(r.path, m): r for r in routes for m in (r.methods or set()) if m != "HEAD"}
    operations = []
    for path, item in spec["paths"].items():
        if not is_agent_path(path):
            continue
        for method, op in item.items():
            route = by_key.get((path, method.upper()))
            if route is not None:
                operations.append(_operation(route, method, op))
    operations.sort(key=lambda o: (o["path"], o["method"]))
    return {
        "title": "FinPilot agent API",
        "base_path": AGENT_PREFIX,
        "auth": {
            "header": "X-API-Key: <agent key>",
            "scopes": {
                "read": "GET routes; accepted by read and write keys",
                "write": "everything a read key may do plus the writes and file previews marked scope=write",
                "ingest": "none of these routes (an ingest key only posts notifications)",
            },
            "wrong_scope": "403; unknown, revoked or expired key: 401",
        },
        "limits": limits.published(),
        "errors": 'Errors are {"detail": "..."}; 404 for an unknown or another user\'s id, 409 for a refused conflict, 429 with Retry-After.',
        "semantics": SEMANTICS,
        "routes": operations,
        "schemas": spec.get("components", {}).get("schemas", {}),
    }


def render_json(app: FastAPI) -> dict[str, Any]:
    return build(app)


def render_markdown(app: FastAPI) -> str:
    doc = build(app)
    lines = [
        f"# {doc['title']}",
        "",
        f"Authenticate with `{doc['auth']['header']}`. Scopes: "
        + "; ".join(f"`{k}`: {v}" for k, v in doc["auth"]["scopes"].items()),
        "",
        "## Limits",
        *[f"- {k}: {v}" for k, v in doc["limits"].items()],
        "",
        "## What you must know",
        SEMANTICS["sign_convention"],
        "",
        "## Endpoints",
    ]
    for op in doc["routes"]:
        lines.append(f"**{op['method']} {op['path']}** [{op['scope']}]: {op['summary']}")
    lines += ["", "## Not reachable", *[f"- {item}" for item in SEMANTICS["cannot_reach"]]]
    return "\n".join(lines)


def render_summary(app: FastAPI) -> dict[str, list[str]]:
    doc = build(app)
    return {
        "routes": [f"{o['method']} {o['path']} [{o['scope']}]: {o['summary']}" for o in doc["routes"]],
        "_meta": ["GET /api/agent/docs is the full machine-readable reference."],
    }
