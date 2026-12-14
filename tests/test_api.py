import hashlib
import io
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import nestledger.app as application
from nestledger import database
from nestledger.statement_import import (
    ExtractionResult,
    ParsedStatement,
    ParsedTransaction,
)

TOKEN = "test-api-token"


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        application.app.config.update(
            TESTING=True,
            DATABASE=str(Path(self.temporary.name) / "test.sqlite3"),
            STATEMENTS_DIR=str(Path(self.temporary.name) / "statements"),
            SECRET_KEY="test",
            API_TOKEN=TOKEN,
        )
        with application.app.app_context():
            database.close_db()
            database.init_db()
        self.client = application.app.test_client()

    def tearDown(self):
        application.app.config["API_TOKEN"] = None
        self.temporary.cleanup()

    def headers(self):
        return {"Authorization": f"Bearer {TOKEN}"}

    def _get(self, path, **kwargs):
        return self.client.get(path, headers=self.headers(), **kwargs)

    def _post(self, path, **kwargs):
        return self.client.post(path, headers=self.headers(), **kwargs)

    def _patch(self, path, **kwargs):
        return self.client.patch(path, headers=self.headers(), **kwargs)

    def _put(self, path, **kwargs):
        return self.client.put(path, headers=self.headers(), **kwargs)

    def _delete(self, path, **kwargs):
        return self.client.delete(path, headers=self.headers(), **kwargs)

    def category_id(self, name="Groceries"):
        with application.app.app_context():
            return database.get_category_by_name(name)["id"]

    # ------------------------------------------------------------------
    # Meta and authentication
    # ------------------------------------------------------------------

    def test_health_is_public_and_api_is_open_without_a_token(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["status"], "ok")

        for index, token in enumerate((None, "", "   ")):
            with self.subTest(token=token):
                application.app.config["API_TOKEN"] = token
                self.assertEqual(self.client.get("/api/context").status_code, 200)
                self.assertEqual(
                    self.client.post(
                        "/api/categories", json={"name": f"Open category {index}"}
                    ).status_code,
                    201,
                )
                self.assertEqual(self.client.get("/api/health").status_code, 200)

    def test_bearer_token_is_required_and_csrf_is_exempt(self):
        self.assertEqual(self.client.get("/api/context").status_code, 401)
        wrong = self.client.get(
            "/api/context", headers={"Authorization": "Bearer wrong"}
        )
        self.assertEqual(wrong.status_code, 401)
        self.assertEqual(wrong.headers["WWW-Authenticate"], "Bearer")
        self.assertEqual(wrong.json["error"]["code"], "unauthorized")

        query_token = self.client.get(f"/api/context?token={TOKEN}")
        self.assertEqual(query_token.status_code, 401)

        response = self._post("/api/categories", json={"name": "API category"})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["category"]["name"], "API category")

    def test_openapi_and_context(self):
        document = self._get("/api/openapi.json")
        self.assertEqual(document.status_code, 200)
        self.assertEqual(document.json["openapi"], "3.1.0")
        self.assertIn("/transactions/{transaction_id}", document.json["paths"])

        context = self._get("/api/context")
        self.assertEqual(context.status_code, 200)
        self.assertIn("current_month", context.json)
        self.assertIn(
            "Groceries", [item["name"] for item in context.json["categories"]]
        )

    def test_errors_use_the_documented_envelope(self):
        missing = self._get("/api/transactions/99999")
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.json["error"]["code"], "not_found")

        invalid_month = self._get("/api/spending/summary?month=nope")
        self.assertEqual(invalid_month.status_code, 422)
        self.assertEqual(invalid_month.json["error"]["code"], "validation_error")

        malformed = self._post(
            "/api/categories",
            data="{not json",
            content_type="application/json",
        )
        self.assertEqual(malformed.status_code, 422)

    # ------------------------------------------------------------------
    # Categories and filters
    # ------------------------------------------------------------------

    def test_category_lifecycle(self):
        created = self._post("/api/categories", json={"name": "Travel"})
        self.assertEqual(created.status_code, 201)
        category_id = created.json["category"]["id"]

        duplicate = self._post("/api/categories", json={"name": "Travel"})
        self.assertEqual(duplicate.status_code, 409)

        fetched = self._get(f"/api/categories/{category_id}")
        self.assertEqual(
            fetched.json["category"], {"id": category_id, "name": "Travel"}
        )

        renamed = self._patch(
            f"/api/categories/{category_id}", json={"name": "Vacations"}
        )
        self.assertEqual(renamed.status_code, 200)
        self.assertEqual(renamed.json["category"]["name"], "Vacations")

        listed = self._get("/api/categories")
        self.assertIn("Vacations", [row["name"] for row in listed.json["categories"]])

        self.assertEqual(
            self._delete(f"/api/categories/{category_id}").status_code, 204
        )
        self.assertEqual(self._get(f"/api/categories/{category_id}").status_code, 404)

    def test_filter_lifecycle_and_existing_transactions(self):
        with application.app.app_context():
            import_id = database.create_import(
                "a" * 64,
                "seed.pdf",
                [
                    {
                        "source_row": 0,
                        "transaction_date": "2026-11-02",
                        "original_description": "CORNER MARKET",
                        "merchant": "Corner Market",
                        "normalized_merchant": "corner market",
                        "amount_cents": 1200,
                        "category_id": None,
                    }
                ],
                statement_posting_date="2026-11-05",
                status="confirmed",
            )

        category_id = self.category_id("Groceries")
        created = self._post(
            "/api/filters",
            json={
                "pattern": "Corner Market",
                "match_type": "contains",
                "category_id": category_id,
            },
        )
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json["matched_transactions"], 1)
        filter_id = created.json["filter"]["id"]

        with application.app.app_context():
            transaction = database.list_transactions(import_id=import_id)[0]
            self.assertEqual(transaction["category_id"], category_id)

        updated = self._patch(
            f"/api/filters/{filter_id}",
            json={"excluded": True, "category_id": None},
        )
        self.assertEqual(updated.status_code, 200)
        self.assertTrue(updated.json["filter"]["excluded"])

        listed = self._get("/api/filters")
        self.assertIn(filter_id, [row["id"] for row in listed.json["filters"]])

        self.assertEqual(self._delete(f"/api/filters/{filter_id}").status_code, 204)
        self.assertEqual(self._delete(f"/api/filters/{filter_id}").status_code, 404)

    # ------------------------------------------------------------------
    # Transactions and spending
    # ------------------------------------------------------------------

    def test_transaction_patch_bulk_and_summary(self):
        category_id = self.category_id("Groceries")
        with application.app.app_context():
            import_id = database.create_import(
                "b" * 64,
                "seed.pdf",
                [
                    {
                        "source_row": 0,
                        "transaction_date": "2026-11-02",
                        "original_description": "MARKET ONE",
                        "merchant": "Market One",
                        "normalized_merchant": "market one",
                        "amount_cents": 1000,
                        "category_id": None,
                    },
                    {
                        "source_row": 1,
                        "transaction_date": "2026-11-03",
                        "original_description": "MARKET TWO",
                        "merchant": "Market Two",
                        "normalized_merchant": "market two",
                        "amount_cents": 2000,
                        "category_id": None,
                    },
                ],
                card_name="Test Card",
                statement_posting_date="2026-11-05",
                status="confirmed",
            )
            transactions = database.list_transactions(import_id=import_id)

        first_id = transactions[0]["id"]
        patched = self._patch(
            f"/api/transactions/{first_id}",
            json={"category": "Groceries", "amount": "12.34", "save_rule": True},
        )
        self.assertEqual(patched.status_code, 200)
        self.assertEqual(patched.json["transaction"]["amount_cents"], 1234)
        self.assertEqual(patched.json["transaction"]["category_id"], category_id)

        with application.app.app_context():
            rule = database.get_filter_by_pattern(
                patched.json["transaction"]["normalized_merchant"], "exact"
            )
            self.assertIsNotNone(rule)
            self.assertEqual(rule["category_id"], category_id)

        second_id = transactions[1]["id"]
        bulk = self._post(
            "/api/transactions/bulk-categorize",
            json={
                "assignments": [
                    {"transaction_id": second_id, "category_id": category_id}
                ]
            },
        )
        self.assertEqual(bulk.status_code, 200)
        self.assertEqual(bulk.json["updated"], 1)

        invalid = self._post(
            "/api/transactions/bulk-categorize",
            json={
                "assignments": [{"transaction_id": 99999, "category_id": category_id}]
            },
        )
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(invalid.json["error"]["details"]["invalid"][0]["index"], 0)

        listed = self._get("/api/transactions", query_string={"month": "2026-11"})
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json["meta"]["total"], 2)

        summary = self._get(
            "/api/spending/summary",
            query_string={"month": "2026-11", "card": "Test Card"},
        )
        self.assertEqual(summary.status_code, 200)
        self.assertEqual(
            summary.json["total_cents"], 1234 + transactions[1]["amount_cents"]
        )
        self.assertEqual(summary.json["transaction_count"], 2)

    # ------------------------------------------------------------------
    # Statement uploads
    # ------------------------------------------------------------------

    @patch("nestledger.services.parse_statement")
    @patch("nestledger.services.extract_pdf_text")
    def test_statement_upload_confirm_duplicate_and_delete(self, extract, parse):
        extract.return_value = ExtractionResult("redacted", "text")
        parse.return_value = ParsedStatement(
            issuer="Chase",
            period_start=date(2026, 11, 1),
            period_end=date(2026, 11, 30),
            closing_date=date(2026, 11, 20),
            transactions=[
                ParsedTransaction(
                    transaction_date=date(2026, 11, 4),
                    description="SAMPLE GROCERY #123",
                    merchant="SAMPLE GROCERY",
                    amount=Decimal("25.50"),
                )
            ],
        )
        payload = b"%PDF-1.7\nsynthetic api"
        uploaded = self._post(
            "/api/statements",
            data={"file": (io.BytesIO(payload), "statement.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(uploaded.status_code, 201)
        self.assertEqual(uploaded.json["status"], "imported")
        import_id = uploaded.json["import"]["id"]
        self.assertEqual(uploaded.json["import"]["status"], "draft")
        self.assertEqual(uploaded.json["import"]["transaction_count"], 1)

        digest = hashlib.sha256(payload).hexdigest()
        archived = Path(application.app.config["STATEMENTS_DIR"]) / f"{digest}.pdf"
        self.assertEqual(archived.read_bytes(), payload)

        duplicate = self._post(
            "/api/statements",
            data={"file": (io.BytesIO(payload), "again.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(duplicate.status_code, 200)
        self.assertEqual(duplicate.json["status"], "duplicate")
        self.assertEqual(duplicate.json["import"]["id"], import_id)

        pdf = self._get(f"/api/imports/{import_id}/pdf")
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf.mimetype, "application/pdf")
        self.assertEqual(pdf.data, payload)
        pdf.close()

        transactions = self._get(f"/api/imports/{import_id}/transactions").json[
            "transactions"
        ]
        transaction_id = transactions[0]["id"]
        category_id = self.category_id("Groceries")
        updated = self._patch(
            f"/api/transactions/{transaction_id}",
            json={"category_id": category_id},
        )
        self.assertEqual(updated.status_code, 200)

        confirmed = self._post(
            f"/api/imports/{import_id}/confirm",
            json={"card_name": "Chase Freedom"},
        )
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(confirmed.json["import"]["status"], "confirmed")
        self.assertEqual(confirmed.json["import"]["card_name"], "Chase Freedom")

        summary = self._get("/api/spending/summary", query_string={"month": "2026-11"})
        self.assertEqual(summary.json["total_cents"], 2550)

        self.assertEqual(self._delete(f"/api/imports/{import_id}").status_code, 204)
        self.assertFalse(archived.exists())
        self.assertEqual(self._get(f"/api/imports/{import_id}").status_code, 404)

    def test_import_patch_updates_card_name_without_confirming(self):
        with application.app.app_context():
            import_id = database.create_import(
                "c" * 64,
                "seed.pdf",
                [
                    {
                        "source_row": 0,
                        "transaction_date": "2026-11-02",
                        "original_description": "MARKET",
                        "merchant": "Market",
                        "normalized_merchant": "market",
                        "amount_cents": 1000,
                        "category_id": None,
                    }
                ],
            )
        patched = self._patch(
            f"/api/imports/{import_id}", json={"card_name": "Draft Card"}
        )
        self.assertEqual(patched.status_code, 200)
        self.assertEqual(patched.json["import"]["card_name"], "Draft Card")
        self.assertEqual(patched.json["import"]["status"], "draft")
        # Missing card_name is a validation error
        self.assertEqual(
            self._patch(f"/api/imports/{import_id}", json={}).status_code, 422
        )
        self.assertEqual(
            self._patch("/api/imports/99999", json={"card_name": "X"}).status_code, 404
        )

    def test_statement_upload_rejects_missing_or_non_pdf_files(self):
        missing = self._post("/api/statements")
        self.assertEqual(missing.status_code, 422)
        self.assertEqual(missing.json["error"]["code"], "validation_error")

        not_pdf = self._post(
            "/api/statements",
            data={"file": (io.BytesIO(b"text"), "notes.txt")},
            content_type="multipart/form-data",
        )
        self.assertEqual(not_pdf.status_code, 422)
        self.assertEqual(not_pdf.json["error"]["code"], "invalid_statement")

    def test_batch_statement_upload_returns_partial_results(self):
        response = self._post(
            "/api/statements",
            data={
                "files": [
                    (io.BytesIO(b"text"), "notes.txt"),
                    (io.BytesIO(b"text"), "more.txt"),
                ]
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 207)
        self.assertEqual(len(response.json["results"]), 2)
        self.assertTrue(
            all(item["status"] == "error" for item in response.json["results"])
        )

    def test_confirm_requires_a_card_name_and_categories(self):
        with application.app.app_context():
            import_id = database.create_import(
                "c" * 64,
                "seed.pdf",
                [
                    {
                        "source_row": 0,
                        "transaction_date": "2026-11-02",
                        "original_description": "UNFILED",
                        "merchant": "Unfiled",
                        "normalized_merchant": "unfiled",
                        "amount_cents": 900,
                        "category_id": None,
                    }
                ],
                statement_posting_date="2026-11-05",
            )

        no_card = self._post(f"/api/imports/{import_id}/confirm", json={})
        self.assertEqual(no_card.status_code, 422)

        uncategorized = self._post(
            f"/api/imports/{import_id}/confirm",
            json={"card_name": "Test Card"},
        )
        self.assertEqual(uncategorized.status_code, 409)
        with application.app.app_context():
            transaction_id = database.list_transactions(import_id=import_id)[0]["id"]
        self.assertEqual(
            uncategorized.json["error"]["details"]["transaction_ids"],
            [transaction_id],
        )

    # ------------------------------------------------------------------
    # IRA strategies
    # ------------------------------------------------------------------

    def test_strategy_crud_by_id_and_slug(self):
        payload = {
            "name": "API Plan",
            "risk_score": 6,
            "categories": [
                {
                    "name": "US stocks",
                    "holdings": [
                        {
                            "asset": "Index fund",
                            "ticker": "INDEX",
                            "allocation_bps": 6000,
                        }
                    ],
                },
                {
                    "name": "Bonds",
                    "holdings": [
                        {
                            "asset": "Treasury fund",
                            "ticker": "BOND",
                            "allocation_bps": 4000,
                        }
                    ],
                },
            ],
        }
        created = self._post("/api/strategies", json=payload)
        self.assertEqual(created.status_code, 201)
        strategy = created.json["strategy"]
        self.assertEqual(strategy["slug"], "api-plan")
        self.assertEqual(strategy["risk_score"], 6)
        self.assertEqual(len(strategy["holdings"]), 2)

        duplicate = self._post("/api/strategies", json=payload)
        self.assertEqual(duplicate.status_code, 409)

        by_id = self._get(f"/api/strategies/{strategy['id']}")
        self.assertEqual(by_id.json["strategy"]["name"], "API Plan")
        by_slug = self._get("/api/strategies/api-plan")
        self.assertEqual(by_slug.json["strategy"]["id"], strategy["id"])

        payload["risk_score"] = 8
        replaced = self._put(f"/api/strategies/{strategy['id']}", json=payload)
        self.assertEqual(replaced.status_code, 200)
        self.assertEqual(replaced.json["strategy"]["risk_score"], 8)

        listed = self._get("/api/strategies")
        self.assertIn("API Plan", [row["name"] for row in listed.json["strategies"]])

        self.assertEqual(self._delete("/api/strategies/api-plan").status_code, 204)
        self.assertEqual(self._get("/api/strategies/api-plan").status_code, 404)

    def test_strategy_import_draft_and_confirm(self):
        csv_content = (
            b"Strategy,Category,Asset,Ticker,Allocation\n"
            b"API Imported,Stocks,Index fund,INDEX,70.00%\n"
            b"API Imported,Bonds,Treasury fund,BOND,30.00%\n"
        )
        imported = self._post(
            "/api/strategies/import",
            data={"file": (io.BytesIO(csv_content), "api-imported.csv")},
            content_type="multipart/form-data",
        )
        self.assertEqual(imported.status_code, 201)
        batch = imported.json["batch"]
        self.assertEqual(len(batch["items"]), 1)
        self.assertEqual(batch["items"][0]["name"], "API Imported")

        with application.app.app_context():
            self.assertIsNone(database.get_ira_strategy_by_name("API Imported"))

        fetched = self._get(f"/api/strategies/imports/{batch['id']}")
        self.assertEqual(fetched.status_code, 200)

        confirmed = self._post(
            f"/api/strategies/imports/{batch['id']}/confirm",
            json={"risk_scores": [7]},
        )
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(confirmed.json["strategies"][0]["risk_score"], 7)
        self.assertEqual(
            confirmed.json["strategies"][0]["source_filename"], "api-imported.csv"
        )

        conflict = self._post(
            "/api/strategies/import",
            data={"file": (io.BytesIO(csv_content), "again.csv")},
            content_type="multipart/form-data",
        )
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json["error"]["code"], "conflict")

    def test_strategy_import_validation_and_batch_delete(self):
        invalid = self._post(
            "/api/strategies/import",
            data={
                "file": (
                    io.BytesIO(
                        b"Strategy,Category,Asset,Ticker,Allocation\n"
                        b"Bad,Stocks,Index fund,INDEX,90.00%\n"
                    ),
                    "bad.csv",
                )
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(invalid.status_code, 422)

        csv_content = (
            b"Strategy,Category,Asset,Ticker,Allocation\n"
            b"Discard Me,Stocks,Index fund,INDEX,100.00%\n"
        )
        imported = self._post(
            "/api/strategies/import",
            data={"file": (io.BytesIO(csv_content), "discard.csv")},
            content_type="multipart/form-data",
        )
        batch_id = imported.json["batch"]["id"]
        self.assertEqual(
            self._delete(f"/api/strategies/imports/{batch_id}").status_code, 204
        )
        self.assertEqual(
            self._get(f"/api/strategies/imports/{batch_id}").status_code, 404
        )


if __name__ == "__main__":
    unittest.main()
