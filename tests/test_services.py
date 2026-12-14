import unittest
from datetime import date
from decimal import Decimal

from nestledger import services


class ServiceHelperTests(unittest.TestCase):
    def test_parse_cents_accepts_text_and_numbers(self):
        self.assertEqual(services.parse_cents("$1,234.56"), 123456)
        self.assertEqual(services.parse_cents("25.50"), 2550)
        self.assertEqual(services.parse_cents("-25.50"), -2550)
        self.assertEqual(services.parse_cents(1234), 1234)
        self.assertEqual(services.parse_cents(Decimal("10.005")), 1001)

    def test_parse_cents_rejects_invalid_amounts(self):
        for value in ("", " ", "abc", "NaN", "Infinity", True, None):
            with self.subTest(value=value):
                with self.assertRaises(services.ValidationError):
                    services.parse_cents(value)

    def test_month_bounds(self):
        start, next_start = services.month_bounds("2026-11")
        self.assertEqual(start, date(2026, 11, 1))
        self.assertEqual(next_start, date(2026, 12, 1))

        start, next_start = services.month_bounds("2026-12")
        self.assertEqual(start, date(2026, 12, 1))
        self.assertEqual(next_start, date(2027, 1, 1))

        with self.assertRaises(services.ValidationError):
            services.month_bounds("not-a-month")

        fallback, _ = services.month_bounds("not-a-month", fallback=True)
        self.assertEqual(fallback, date.today().replace(day=1))

    def test_apply_filters_prefers_first_category_and_any_exclusion(self):
        filters = [
            {
                "pattern": "grocery",
                "match_type": "contains",
                "category_id": 3,
                "excluded": 0,
            },
            {
                "pattern": "sample grocery",
                "match_type": "exact",
                "category_id": 7,
                "excluded": 1,
            },
        ]
        normalized, category_id, excluded = services.apply_filters(
            "Sample Grocery #123", filters
        )
        self.assertEqual(normalized, "sample grocery")
        self.assertEqual(category_id, 3)
        self.assertTrue(excluded)

    def test_statement_path_rejects_invalid_identifiers(self):
        for value in ("", "short", "../" * 20, "z" * 64):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    services.statement_path(value)

    def test_service_errors_map_to_http_statuses(self):
        self.assertEqual(services.ValidationError("x").status_code, 422)
        self.assertEqual(services.NotFound("x").status_code, 404)
        self.assertEqual(services.Conflict("x").status_code, 409)
        self.assertEqual(services.ValidationError("x").code, "validation_error")


if __name__ == "__main__":
    unittest.main()
