# NestLedger

NestLedger is a local Flask application for IRA allocation planning and
credit-card spending analysis. It imports private strategy CSVs and statement
PDFs, applies reusable merchant filters, and stores strategies and the reviewed
ledger in SQLite.

Supported statement issuers:

- Chase
- Capital One
- Discover
- Apple Card / Goldman Sachs
- American Express

## System Requirements

- Python 3.10 or newer
- Poppler (`pdftotext` and `pdftoppm`)
- Tesseract with English language data for scanned PDFs

On Arch Linux:

```bash
sudo pacman -S --needed poppler tesseract tesseract-data-eng
```

On Debian or Ubuntu:

```bash
sudo apt install poppler-utils tesseract-ocr tesseract-ocr-eng
```

PDFs with embedded text only require Poppler. Tesseract is invoked only when
embedded text does not contain recognizable transaction rows. No statement
content is sent to an external service.

## Run

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .
cp .env.example .env   # optional: set NESTLEDGER_API_TOKEN here
python -m flask --app nestledger.app:app run --host=0.0.0.0 --port=5000 --reload
```

Open `http://127.0.0.1:5000`

## Docker

Build the image:

```bash
docker build -t nestledger .
```

Run it with a persistent named volume for the SQLite database and uploaded statements:

```bash
docker run --rm \
  --name nestledger \
  -p 127.0.0.1:8000:8000 \
  --env-file .env \
  -v nestledger-data:/app/data \
  nestledger
```

Open `http://127.0.0.1:8000`

The `--env-file .env` flag reads `NESTLEDGER_API_TOKEN` (and any other
variables) from your local `.env`. Create it from `.env.example` first; omitting
the flag leaves the API unauthenticated.

## API

NestLedger exposes a JSON API under `/api` for agents, scripts, and the web UI. At
startup the app loads `.env` from the project root (or `NESTLEDGER_ROOT` when
set). Real environment variables take precedence, so a Kubernetes Secret or
`docker --env-file` can override the file.

If `NESTLEDGER_API_TOKEN` is unset or blank, the API does not require
authentication. If it is set, every endpoint except `/health` requires:

```text
Authorization: Bearer <NESTLEDGER_API_TOKEN>
```

For local use, copy the example file and fill in a token:

```bash
cp .env.example .env
openssl rand -hex 32   # paste the result into .env
```

Then load it in your shell and call the API:

```bash
set -a
. ./.env
set +a

export NESTLEDGER_URL="http://127.0.0.1:8000"
export AUTH="Authorization: Bearer $NESTLEDGER_API_TOKEN"

curl -s "$NESTLEDGER_URL/api/health"
curl -s -H "$AUTH" "$NESTLEDGER_URL/api/context"
curl -s -H "$AUTH" "$NESTLEDGER_URL/api/openapi.json"
```

Leaving the token blank makes every API endpoint reachable without
authentication. Only do that on a trusted or local network; set a token for any
shared or publicly reachable deployment.

Upload one or more statement PDFs. A single upload returns the draft import
(`201`), a duplicate returns the existing import (`200`), and a batch returns
`207` with one result per file:

```bash
curl -s -H "$AUTH" -F "file=@statement.pdf" \
  "$NESTLEDGER_URL/api/statements"

curl -s -H "$AUTH" \
  "$NESTLEDGER_URL/api/imports/1/transactions"

curl -s -X PATCH -H "$AUTH" -H "Content-Type: application/json" \
  -d '{"category_id": 1}' \
  "$NESTLEDGER_URL/api/transactions/42"

curl -s -X POST -H "$AUTH" -H "Content-Type: application/json" \
  -d '{"assignments": [{"transaction_id": 43, "excluded": true}]}' \
  "$NESTLEDGER_URL/api/transactions/bulk-categorize"

curl -s -X POST -H "$AUTH" -H "Content-Type: application/json" \
  -d '{"card_name": "Chase Freedom"}' \
  "$NESTLEDGER_URL/api/imports/1/confirm"
```

Endpoint groups:

- **Meta:** `GET /health`, `/`, `/openapi.json`, `/context`
- **Statements:** `POST /statements`, `GET /imports`,
  `GET|PATCH|DELETE /imports/{id}`, `GET /imports/{id}/transactions`,
  `POST /imports/{id}/confirm`, `GET /imports/{id}/pdf`
- **Transactions:** `GET /transactions`, `GET|PATCH /transactions/{id}`,
  `POST /transactions/bulk-categorize`
- **Categories:** `GET|POST /categories`, `GET|PATCH|DELETE /categories/{id}`
- **Filters:** `GET|POST /filters`, `PATCH|DELETE /filters/{id}`
- **Spending:** `GET /spending/summary`
- **IRA strategies:** `GET|POST /strategies`, `GET|PUT|DELETE /strategies/{id-or-slug}`,
  `POST /strategies/import`, `GET /strategies/imports`,
  `GET|DELETE /strategies/imports/{id}`,
  `POST /strategies/imports/{id}/confirm`

Money is represented in integer cents as `amount_cents`; strategy weights use
integer basis points as `allocation_bps` (10000 = 100%). Dates are ISO `YYYY-MM-DD`
and statement months are `YYYY-MM`. Errors use:

```json
{"error": {"code": "validation_error", "message": "Enter a valid dollar amount"}}
```

Validation failures return `422`, missing resources `404`, and conflicts `409`.
The full contract is available from `/api/openapi.json`.

The web UI is a thin client over the same API: Flask in `app.py` only renders
read-only HTML shells, all creates/updates/deletes from the browser go through
`fetch()` to `/api` (see `static/api.js` with Bearer token from `localStorage`).
There are no HTML form posts for mutations; `POST` to old HTML paths returns
`404/405`.

## Tests

```bash
python -m unittest discover -v
```

Tests use synthetic statement text and do not contain personal or card data.

## Spending Analyzer

Importing a credit-card statement creates a draft of its transactions for review and categorization. Merchant filters can automatically assign categories, exclude payments, and remember decisions for future statements. Once confirmed, transactions become available in the spending analyzer, where they can be filtered by card, merchant, category, and date to understand spending patterns.

## IRA Strategies

Open **IRA > Strategies**, select **Import CSV**, and upload a UTF-8 CSV with
this format:

```csv
Strategy,Category,Asset,Ticker,Allocation
High risk,US stocks,iShares Core S&P 500 ETF,IVV,27.00%
High risk,US stocks,Vanguard Russell 1000 Growth ETF,VONG,18.00%
High risk,Total,,,100.00%
```

Allocations excluding the optional `Total` row must add up to 100%. The
strategy appears in the strategy switcher automatically. CSV files are
validated in memory and are not retained after import. Strategies can be
edited, replaced from another CSV, or deleted through the UI. Each strategy has
a risk score from 1 (lowest) to 10 (highest); analyzer choices are ordered by
risk score and then alphabetically.

Use **IRA > Analyzer** to switch between imported strategies, review target
allocations, and run the deposit and rebalancing calculators.
