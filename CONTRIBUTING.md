# Contributing

Thanks for helping. Please open an issue before a large change so the direction can be agreed.

## Setup

```bash
# backend (Python 3.12, uv)
docker compose -f docker-compose.test.yml up -d        # throwaway Postgres on 127.0.0.1:55432
export TEST_DATABASE_URL=postgresql+asyncpg://finpilot_test:finpilot_test@127.0.0.1:55432/finpilot_test
cd backend && uv sync --frozen

# frontend (Node 22)
cd frontend && npm ci
```

The README ("Development") explains how to run the API and the web app outside Docker.

## Checks (CI runs the same)

```bash
cd backend && uv run ruff check . && uv run ruff format --check . && uv run mypy app && uv run pytest -q
uv run ruff check ../mcp && uv run ruff format --check ../mcp && python -m unittest discover -s ../mcp
cd frontend && npx tsc --noEmit && npx eslint src && npm test && npm run build
```

Backend tests use a real PostgreSQL, not mocks. Add a test with every behaviour change. Test data
must be invented: no real names, IBANs, merchants from your own statements or amounts.

## Commits and pull requests

- One logical change per commit. The subject is a plain, capitalised sentence in the imperative or
  descriptive mood, optionally prefixed with the area and a colon (`Budgets: ...`, `MCP: ...`,
  `Agent API: ...`). Keep it short; use the body for the why.
- No generated-by or co-author trailers.
- Describe what changed and how you tested it in the pull request. Keep it focused and rebased on
  the default branch.
- Do not commit `.env`, keys, database dumps or real statements.

## Reporting bugs and security issues

Use the issue templates. For vulnerabilities follow [SECURITY.md](SECURITY.md).
By contributing you agree your work is released under the [MIT license](LICENSE).
