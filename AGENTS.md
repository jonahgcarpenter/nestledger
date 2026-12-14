# AGENTS.md — Technical documentation for agents and scripts

This is the technical contract for automating NestLedger. For user-facing
usage, see `README.md`.

## Base URL and discovery

- API base: `/api` (no version prefix).
- `GET /api/health` → `{"status": "ok", "version": "..."}`. Public, no auth.
- `GET /api/` → `{"name": "NestLedger API", "version": "v1", "docs": "/api/openapi.json"}`.
- `GET /api/openapi.json` → full OpenAPI 3.1 contract (source: `src/nestledger/openapi.py`).
- `GET /api/context` → `{categories, cards, months, current_month}`. Use this to resolve names to ids before writing.

## Authentication

- At startup the app loads `.env` from `NESTLEDGER_ROOT` (or cwd). Real environment variables override the file, so Docker `--env-file` or a Secret works.
- If `NESTLEDGER_API_TOKEN` is unset or blank, the API is open.
- If set, every endpoint except `GET /api/health` requires:

  ```text
  Authorization: Bearer <NESTLEDGER_API_TOKEN>
  ```

  Failures return `401 {"error": {"code": "unauthorized", ...}}` with `WWW-Authenticate: Bearer`.
- The browser UI uses the same header via `fetch()` (`src/nestledger/static/api.js`, token in `localStorage` behind the “API token” badge). There are no HTML form posts for mutations; Flask in `src/nestledger/app.py` only renders `GET` shells.

```bash
cp .env.example .env
openssl rand -hex 32   # paste into .env as NESTLEDGER_API_TOKEN
set -a; . ./.env; set +a
export NESTLEDGER_URL="http://127.0.0.1:8000"
export AUTH="Authorization: Bearer $NESTLEDGER_API_TOKEN"
curl -s "$NESTLEDGER_URL/api/health"
curl -s -H "$AUTH" "$NESTLEDGER_URL/api/context"
curl -s -H "$AUTH" "$NESTLEDGER_URL/api/openapi.json"
```

Only expose an instance with a blank token on a trusted local network.

## Conventions

- Money: integer cents as `amount_cents`. Strategy weights: integer basis points as `allocation_bps` (`10000` = 100%).
- Dates: ISO `YYYY-MM-DD`. Statement months: `YYYY-MM` (posting-date based).
- Errors: `{"error": {"code": "...", "message": "...", "details?": ...}}`.
  - `422` validation, `404` missing, `409` conflict (e.g. uncategorized rows on confirm, duplicate strategy name), `401` auth, `413` too large.
- Pagination: `?limit=&offset=` → `{..., "meta": {count, limit, offset, total}}`.

## Endpoint groups

- **Statements:** `POST /api/statements`, `GET /api/imports`, `GET|PATCH|DELETE /api/imports/{id}`, `GET /api/imports/{id}/transactions`, `POST /api/imports/{id}/confirm`, `GET /api/imports/{id}/pdf`
- **Transactions:** `GET /api/transactions`, `GET|PATCH /api/transactions/{id}`, `POST /api/transactions/bulk-categorize`
- **Categories:** `GET|POST /api/categories`, `GET|PATCH|DELETE /api/categories/{id}`
- **Filters:** `GET|POST /api/filters`, `PATCH|DELETE /api/filters/{id}`
- **Spending:** `GET /api/spending/summary`
- **IRA strategies:** `GET|POST /api/strategies`, `GET|PUT|DELETE /api/strategies/{id-or-slug}`, `POST /api/strategies/import`, `GET /api/strategies/imports`, `GET|DELETE /api/strategies/imports/{id}`, `POST /api/strategies/imports/{id}/confirm`

## Statement submission flow (what the UI does)

1. Upload: `POST /api/statements` with `multipart/form-data` (`file` for one PDF, `files` for batch). Single returns `201` imported or `200` duplicate (`{status, message, import}`); batch returns `207 {results: [...]}`. Max 16 MB per file, 128 MB total. Only `.pdf`.
2. Inspect: `GET /api/imports/{id}` (includes `transactions` + `transaction_count`) or `GET /api/imports/{id}/transactions?limit=&offset=`.
3. Categorize:
   - Single: `PATCH /api/transactions/{id}` with any of `category_id` (int or null), `category` (name), `merchant`, `amount_cents` (int) or `amount` ("12.34"), `transaction_date`, `excluded` (bool), `needs_review` (bool), `save_rule` (bool, remembers exact merchant rule).
   - Batch: `POST /api/transactions/bulk-categorize` with `{"assignments": [{"transaction_id", "category_id"|"category", "excluded"}], "save_rule"?}`. Atomic; invalid rows return `422` with `details.invalid[]`.
   - Filters: `POST /api/filters {pattern, match_type: exact|contains, category_id?, excluded}` applies to existing rows; `PATCH` supports `apply: true` to re-apply.
4. Save card name without confirming: `PATCH /api/imports/{id} {"card_name": "..."}`.
5. Confirm: `POST /api/imports/{id}/confirm {"card_name": "..."}`. Requires card name plus every row categorized or excluded, else `409` with `details.transaction_ids`.
6. Verify: `GET /api/spending/summary?month=YYYY-MM` and `GET /api/transactions?month=...&card=...`. Confirmed analyzer groups by statement posting month.
7. Cleanup: `DELETE /api/imports/{id}` removes import + archived PDF. `GET /api/imports/{id}/pdf` downloads the original (`private, no-store`).

```bash
curl -s -H "$AUTH" -F "file=@statement.pdf" "$NESTLEDGER_URL/api/statements"
curl -s -H "$AUTH" "$NESTLEDGER_URL/api/imports/1/transactions"
curl -s -X PATCH -H "$AUTH" -H "Content-Type: application/json" \
  -d '{"category_id": 1}' "$NESTLEDGER_URL/api/transactions/42"
curl -s -X POST -H "$AUTH" -H "Content-Type: application/json" \
  -d '{"assignments": [{"transaction_id": 43, "excluded": true}]}' \
  "$NESTLEDGER_URL/api/transactions/bulk-categorize"
curl -s -X PATCH -H "$AUTH" -H "Content-Type: application/json" \
  -d '{"card_name": "Chase Freedom"}' "$NESTLEDGER_URL/api/imports/1"
curl -s -X POST -H "$AUTH" -H "Content-Type: application/json" \
  -d '{"card_name": "Chase Freedom"}' "$NESTLEDGER_URL/api/imports/1/confirm"
```

## IRA strategy flow

- List/view: `GET /api/strategies`, `GET /api/strategies/{id-or-slug}` returns `{categories[], holdings[]}` with `allocation` (%) and `allocation_bps`.
- Create/replace via JSON: `POST /api/strategies` / `PUT /api/strategies/{ref}` with `StrategyInput {name, risk_score 1-10, categories[{name, holdings[{asset, ticker?, allocation_bps}]}] | holdings[{category, asset, ticker?, allocation_bps}]}`. Totals must be exactly `10000` bps. Duplicate names → `409`.
- CSV import (same parser as UI): `POST /api/strategies/import[?replace=id]` with `file`/`files` CSV (`Strategy,Category,Asset,Ticker,Allocation`, `100.00%` totals, UTF-8, ≤256 KiB). Returns `201 {batch: {id, items[]}}`. Then `GET /api/strategies/imports/{id}` and `POST .../confirm {"risk_scores": [...]}` (one per item, 1–10). `DELETE` discards drafts. Single-name collision raises `StrategyConflict` → `409`; pass `?replace=` to overwrite (name must match).
- Calculators (deposit/rebalance) are pure client math (`total * allocation / 100`); no endpoint. Compute from `holdings[].allocation`.

## Architecture notes

- `src/nestledger/app.py`: `GET`-only HTML shells. No `POST` form handlers, no CSRF.
- `src/nestledger/api.py`: `Blueprint(url_prefix="/api")`, JSON + Bearer auth, maps `services.ServiceError` → status codes.
- `src/nestledger/services.py`: shared validation/persistence used by both UI shells and API.
- `src/nestledger/serializers.py`, `openapi.py`: JSON shapes and contract.
- `src/nestledger/static/api.js`: browser client (`apiFetch`, token badge).

## Tests

```bash
python -m unittest discover -v
# or: .venv/bin/python -m unittest discover -v
```

- `tests/test_api.py`: auth, CRUD, upload/confirm/duplicate/delete, bulk, strategy import.
- `tests/test_app.py`: shell rendering + “shells call `/api`” hooks + legacy `POST` → `404/405`.
- `tests/test_services.py`, `test_statement_import.py`, `test_strategy_import.py`, `test_database.py`.
- Synthetic fixtures only; no personal/card data.
