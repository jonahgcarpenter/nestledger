# NestLedger

NestLedger is a local app for IRA allocation planning and credit-card spending
analysis. Import private strategy CSVs and statement PDFs, reuse merchant
filters, and keep the reviewed ledger in SQLite on your own machine.

Supported statement issuers:

- Chase
- Capital One
- Discover
- Apple Card / Goldman Sachs
- American Express

No statement content is sent to an external service. PDFs with embedded text
use Poppler; Tesseract runs locally only when embedded text has no usable rows.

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

## Run

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .
cp .env.example .env   # optional: set NESTLEDGER_API_TOKEN here
python -m flask --app nestledger.app:app run --host=0.0.0.0 --port=5000 --reload
```

Open `http://127.0.0.1:5000`

If the browser shows an “API token” badge as required, click it and paste the
same token from your `.env`. The browser stores it locally and uses it for all
edits. See `AGENTS.md` for automation details.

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

Create `.env` from `.env.example` first. Omitting `--env-file` leaves the app
unauthenticated — only do that on a trusted local network.

## Spending Analyzer

1. Open **Spending > Statements** and drop one or more PDFs. Each file is parsed
   into a draft.
2. Open the draft from **Statement history**. Rows highlighted in coral need
   attention.
3. Fix merchant, date, amount, and category. Tick **Exclude** for payments or
   non-spending, and **Remember merchant** to reuse the decision.
4. Enter a **Card name** and choose **Save draft** to pause or **Confirm import**
   when every row is categorized or excluded.
5. Open **Spending > Analyzer** to see confirmed spending for the statement
   month. Filter by month, card, merchant, category, or date.

Use **Spending > Filters** to add merchant patterns (`Contains` or `Exact`)
that auto-assign a category or exclusion to future imports, and to add, rename,
or delete categories. Deleting a category also removes its filters; existing
transactions become uncategorized.

Confirmed imports can be corrected at any time from the review page — changes
update the analyzer immediately. **View original PDF** downloads the archived
statement when available.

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
validated in memory and are not retained after import.

From the strategy list you can **Analyze**, **Edit** holdings and risk score
(1 lowest to 10 highest), or **Delete**. To replace a strategy from a new CSV,
use **Import CSV** and follow the replacement prompt — the CSV strategy name
must match.

Use **IRA > Analyzer** to switch between strategies, review target allocations,
and run the monthly deposit and rebalancing calculators. The calculators run
in your browser from the target percentages.

## Data and privacy

- SQLite database and archived PDFs live under `./data` (or the Docker volume
  `nestledger-data`). Back up that folder to keep history.
- Imports are content-addressed: uploading the same PDF twice reuses the
  original draft.
- For scripting and agent automation, see `AGENTS.md`.
