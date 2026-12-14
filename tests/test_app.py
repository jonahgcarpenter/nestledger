"""HTML shells are read-only. All mutations go through /api (see test_api.py)."""

import tempfile
import unittest
from datetime import date
from pathlib import Path

import nestledger.app as application
from nestledger import database
from nestledger.strategy_import import parse_strategy_csv

DEFAULT_INSTANCE_PATH = Path(application.app.instance_path)
DEFAULT_DATABASE_PATH = Path(application.app.config["DATABASE"])
DEFAULT_STATEMENTS_PATH = Path(application.app.config["STATEMENTS_DIR"])


class AppFlowTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        application.app.config.update(
            TESTING=True,
            DATABASE=str(Path(self.temporary.name) / "test.sqlite3"),
            STATEMENTS_DIR=str(Path(self.temporary.name) / "statements"),
            SECRET_KEY="test",
            API_TOKEN=None,
        )
        with application.app.app_context():
            database.close_db()
            database.init_db()
            for slug, name, risk_score in (
                ("low_risk", "Low risk", 2),
                ("medium_risk", "Medium risk", 5),
                ("high_risk", "High risk", 8),
            ):
                parsed = parse_strategy_csv(
                    (
                        "Strategy,Category,Asset,Ticker,Allocation\n"
                        f"{name},US stocks,Example fund,EXAMPLE,100.00%\n"
                    ).encode(),
                    f"{slug}.csv",
                )
                database.create_ira_strategy(parsed, slug, f"{slug}.csv", risk_score)
        self.client = application.app.test_client()

    def tearDown(self):
        self.temporary.cleanup()

    def test_spending_pages_load(self):
        for path in (
            "/ira/analyzer/low_risk",
            "/spending/analyzer",
            "/spending/statements",
            "/spending/filters",
        ):
            with self.subTest(path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertIn(b"NestLedger", response.data)
                self.assertIn(b'class="brand" href="/">NestLedger</a>', response.data)
                self.assertIn(b'href="/ira/analyzer"', response.data)
                self.assertIn(b'href="/ira/strategies"', response.data)
                self.assertIn(b'href="/spending/analyzer"', response.data)
                self.assertIn(b'href="/spending/statements"', response.data)
                self.assertIn(b'href="/spending/filters"', response.data)
                self.assertIn(b">Analyzer</a>", response.data)
                self.assertIn(b'class="nav-dropdown"', response.data)

        analyzer_page = self.client.get("/ira/analyzer/low_risk").data
        self.assertIn(b'href="/ira/analyzer/low_risk"', analyzer_page)
        self.assertIn(b'href="/ira/analyzer/medium_risk"', analyzer_page)
        self.assertIn(b'href="/ira/analyzer/high_risk"', analyzer_page)
        self.assertLess(
            analyzer_page.index(b'href="/ira/analyzer/low_risk"'),
            analyzer_page.index(b'href="/ira/analyzer/medium_risk"'),
        )
        self.assertLess(
            analyzer_page.index(b'href="/ira/analyzer/medium_risk"'),
            analyzer_page.index(b'href="/ira/analyzer/high_risk"'),
        )

        strategies_page = self.client.get("/ira/strategies").data
        self.assertIn(b'data-delete-strategy="1"', strategies_page)
        self.assertIn(b">Delete</button>", strategies_page)

        statements_page = self.client.get("/spending/statements").data
        self.assertIn(b'id="statementDropZone"', statements_page)
        self.assertIn(b"Drop statement PDFs here", statements_page)
        self.assertIn(b"multiple required", statements_page)

    def test_spending_filters_submit_explicitly_and_allow_empty_dates(self):
        from unittest.mock import patch

        for date_from, date_to in (("", "2026-09-30"), ("2026-09-01", ""), ("", "")):
            with self.subTest(date_from=date_from, date_to=date_to):
                with patch.object(
                    database, "list_transactions", return_value=[]
                ) as transactions:
                    response = self.client.get(
                        "/spending/analyzer",
                        query_string={
                            "month": "2026-09",
                            "q": "Market",
                            "card": "Visa",
                            "category": "1",
                            "from": date_from,
                            "to": date_to,
                        },
                    )
                self.assertEqual(response.status_code, 200)
                transactions.assert_called_once_with(
                    status="confirmed",
                    category_id=1,
                    include_excluded=False,
                    query="Market",
                    card_name="Visa",
                    date_from=date_from or None,
                    date_to=date_to or None,
                    statement_posting_from="2026-09-01",
                    statement_posting_to="2026-10-01",
                )
                self.assertIn(b'type="submit">Apply filters</button>', response.data)
                self.assertIn(b'type="button" data-clear-date="from"', response.data)
                self.assertNotIn(b"requestSubmit", response.data)

    def test_spending_only_includes_statements_posted_this_month(self):
        with application.app.app_context():
            categories = {row["name"]: row["id"] for row in database.list_categories()}
            transaction = {
                "source_row": 0,
                "transaction_date": "2024-01-02",
                "original_description": "CURRENT STATEMENT MERCHANT",
                "merchant": "Current Statement Merchant",
                "normalized_merchant": "current statement merchant",
                "amount_cents": 2500,
                "category_id": categories["Groceries"],
            }
            database.create_import(
                "1" * 64,
                "current.pdf",
                [transaction],
                statement_posting_date=date.today().replace(day=1).isoformat(),
                status="confirmed",
            )
            database.create_import(
                "2" * 64,
                "old.pdf",
                [
                    {
                        **transaction,
                        "transaction_date": date.today().isoformat(),
                        "original_description": "OLD STATEMENT MERCHANT",
                        "merchant": "Old Statement Merchant",
                        "normalized_merchant": "old statement merchant",
                        "category_id": categories["Shopping"],
                    }
                ],
                statement_posting_date="2000-01-31",
                status="confirmed",
            )
            database.create_import(
                "3" * 64,
                "unknown.pdf",
                [
                    {
                        **transaction,
                        "original_description": "UNKNOWN STATEMENT MERCHANT",
                        "merchant": "Unknown Statement Merchant",
                        "normalized_merchant": "unknown statement merchant",
                        "category_id": categories["Dining"],
                    }
                ],
                status="confirmed",
            )

        page = self.client.get("/spending/analyzer").data
        self.assertIn(b"Current Statement Merchant", page)
        self.assertNotIn(b"Old Statement Merchant", page)
        self.assertNotIn(b"Unknown Statement Merchant", page)
        self.assertIn(
            f'type="month" value="{date.today():%Y-%m}"'.encode(),
            page,
        )
        self.assertIn(b'"name": "Groceries"', page)
        self.assertNotIn(b'"name": "Shopping"', page)
        self.assertNotIn(b'"name": "Dining"', page)

        narrowed = self.client.get("/spending/analyzer?from=2025-01-01").data
        self.assertNotIn(b"Current Statement Merchant", narrowed)

        old_month = self.client.get("/spending/analyzer?month=2000-01").data
        self.assertIn(b"Old Statement Merchant", old_month)
        self.assertNotIn(b"Current Statement Merchant", old_month)
        self.assertIn(b'"name": "Shopping"', old_month)
        self.assertNotIn(b'"name": "Groceries"', old_month)
        self.assertIn(b'type="month" value="2000-01"', old_month)

        invalid_month = self.client.get("/spending/analyzer?month=invalid").data
        self.assertIn(b"Current Statement Merchant", invalid_month)
        self.assertIn(
            f'type="month" value="{date.today():%Y-%m}"'.encode(),
            invalid_month,
        )

    def test_default_storage_paths(self):
        expected_data_path = application.PROJECT_ROOT / "data"
        self.assertEqual(DEFAULT_INSTANCE_PATH, expected_data_path)
        self.assertEqual(DEFAULT_DATABASE_PATH, expected_data_path / "nestledger.db")
        self.assertEqual(DEFAULT_STATEMENTS_PATH, expected_data_path / "statements")

    def test_missing_strategies_are_a_valid_first_run(self):
        with application.app.app_context():
            for strategy in database.list_ira_strategies():
                database.delete_ira_strategy(strategy["id"])
            response = self.client.get("/ira/strategies")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"No strategies yet", response.data)
        self.assertIn(b"Import your first strategy", response.data)
        analyzer = self.client.get("/ira/analyzer")
        self.assertEqual(analyzer.status_code, 200)
        self.assertIn(b"Import a strategy before using", analyzer.data)

    def test_section_templates_extend_shared_base(self):
        templates = Path(application.__file__).resolve().parent / "templates"
        page_templates = (
            templates / "ira_strategies" / "index.html",
            templates / "ira_strategies" / "manage.html",
            templates / "ira_strategies" / "import.html",
            templates / "ira_strategies" / "review_import.html",
            templates / "ira_strategies" / "edit.html",
            templates / "spending" / "index.html",
            templates / "spending" / "filters.html",
            templates / "spending" / "statements" / "import.html",
            templates / "spending" / "statements" / "review.html",
        )
        for template in page_templates:
            with self.subTest(template=template):
                self.assertTrue(
                    template.read_text().startswith('{% extends "base.html" %}')
                )
        self.assertFalse((templates / "index.html").exists())
        strategy_page = self.client.get("/ira/analyzer/low_risk").data
        self.assertIn(b'href="/static/app.css"', strategy_page)
        self.assertIn(b'href="/static/ira_strategies.css"', strategy_page)
        self.assertIn(
            b'class="allocation-results table-wrap" tabindex="0" role="region" aria-label="Allocation results"',
            strategy_page,
        )

    def test_shells_call_the_shared_api(self):
        """All mutations go through /api. Shells only render and load api.js."""
        shells = {
            "/spending/statements": [b"/api/statements", b"/api/imports/"],
            "/spending/filters": [b"/api/filters", b"/api/categories"],
            "/ira/strategies": [b"/api/strategies/"],
            "/ira/strategies/import": [b"/api/strategies/import"],
        }
        for path, markers in shells.items():
            with self.subTest(path=path):
                page = self.client.get(path).data
                self.assertEqual(self.client.get(path).status_code, 200)
                self.assertIn(b"/static/api.js", page)
                self.assertIn(b'id="apiTokenBadge"', page)
                for marker in markers:
                    self.assertIn(marker, page)
                # No legacy form posts or CSRF in shells
                self.assertNotIn(b"csrf_token", page)
                self.assertNotIn(b'method="post"', page)

        # Review shells expose API hooks with the ids the JS needs
        with application.app.app_context():
            import_id = database.create_import("e" * 64, "shell.pdf", [])
            batch_id = database.create_ira_strategy_import_batch(
                [
                    (
                        parse_strategy_csv(
                            b"Strategy,Category,Asset,Ticker,Allocation\nShell,Stocks,Fund,T,100.00%\n",
                            "shell.csv",
                        ),
                        "shell.csv",
                    )
                ]
            )
        try:
            review = self.client.get(f"/spending/statements/{import_id}").data
            self.assertIn(b"data-import-id", review)
            self.assertIn(b"/api/imports/", review)
            self.assertIn(b"/api/transactions/", review)

            edit = self.client.get("/ira/strategies/1/edit").data
            self.assertIn(b"/api/strategies/", edit)

            draft = self.client.get(f"/ira/strategies/imports/{batch_id}").data
            self.assertIn(b"/api/strategies/imports/", draft)
            self.assertIn(b"/confirm", draft)
        finally:
            with application.app.app_context():
                database.delete_import(import_id)
                database.delete_ira_strategy_import_batch(batch_id)

    def test_legacy_form_posts_are_gone(self):
        """POSTing to old HTML endpoints no longer works. Use /api instead."""
        for method, path in [
            ("post", "/spending/statements"),
            ("post", "/spending/statements/1"),
            ("post", "/spending/statements/1/delete"),
            ("post", "/spending/filters"),
            ("post", "/spending/filters/1/delete"),
            ("post", "/spending/filters/categories"),
            ("post", "/ira/strategies/import"),
            ("post", "/ira/strategies/imports/1"),
            ("post", "/ira/strategies/imports/1/delete"),
            ("post", "/ira/strategies/1/edit"),
            ("post", "/ira/strategies/1/delete"),
        ]:
            with self.subTest(path=path):
                response = getattr(self.client, method)(path)
                # 405 = GET-only shell rejects POST, 404 = legacy route removed.
                self.assertIn(response.status_code, (404, 405), path)
