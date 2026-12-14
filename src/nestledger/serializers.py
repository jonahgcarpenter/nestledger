"""JSON-safe serializers shared by the HTML and API adapters."""

from __future__ import annotations

import json


def _values(row):
    """Return a plain dict for either a sqlite3.Row or a mapping."""
    return dict(row)


def transaction_dict(row):
    values = _values(row)
    return {
        "id": values.get("id"),
        "import_id": values.get("import_id"),
        "source_row": values.get("source_row"),
        "transaction_date": values.get("transaction_date"),
        "original_description": values.get("original_description"),
        "merchant": values.get("merchant"),
        "normalized_merchant": values.get("normalized_merchant"),
        "amount_cents": values.get("amount_cents"),
        "category_id": values.get("category_id"),
        "category_name": values.get("category_name"),
        "excluded": bool(values.get("excluded", 0)),
        "needs_review": bool(values.get("needs_review", 0)),
        "created_at": values.get("created_at"),
        "updated_at": values.get("updated_at"),
    }


def import_dict(row, transactions=None):
    values = _values(row)
    warnings = values.get("warnings") or "[]"
    if isinstance(warnings, str):
        try:
            warnings = json.loads(warnings)
        except ValueError:
            warnings = []
    data = {
        "id": values.get("id"),
        "filename": values.get("filename"),
        "content_sha256": values.get("content_sha256"),
        "card_name": values.get("card_name"),
        "issuer": values.get("issuer"),
        "statement_start": values.get("statement_start"),
        "statement_end": values.get("statement_end"),
        "statement_posting_date": values.get("statement_posting_date"),
        "status": values.get("status"),
        "extraction_method": values.get("extraction_method"),
        "warnings": warnings,
        "created_at": values.get("created_at"),
        "updated_at": values.get("updated_at"),
        "confirmed_at": values.get("confirmed_at"),
    }
    if "transaction_count" in values:
        data["transaction_count"] = values.get("transaction_count")
    if transactions is not None:
        data["transactions"] = [transaction_dict(t) for t in transactions]
        data["transaction_count"] = len(transactions)
    return data


def category_dict(row):
    values = _values(row)
    return {"id": values.get("id"), "name": values.get("name")}


def filter_dict(row):
    values = _values(row)
    return {
        "id": values.get("id"),
        "pattern": values.get("pattern"),
        "match_type": values.get("match_type"),
        "category_id": values.get("category_id"),
        "category_name": values.get("category_name"),
        "excluded": bool(values.get("excluded", 0)),
        "created_at": values.get("created_at"),
        "updated_at": values.get("updated_at"),
    }


def summary_row(row):
    values = _values(row)
    return {
        "category_id": values.get("category_id"),
        "category": values.get("category"),
        "transaction_count": values.get("transaction_count"),
        "amount_cents": values.get("amount_cents"),
    }


def strategy_summary(row):
    values = _values(row)
    return {
        "id": values.get("id"),
        "name": values.get("name"),
        "slug": values.get("slug"),
        "risk_score": values.get("risk_score"),
        "holding_count": values.get("holding_count"),
        "source_filename": values.get("source_filename"),
        "created_at": values.get("created_at"),
        "updated_at": values.get("updated_at"),
    }


def strategy_dict(strategy):
    """Serialize the hydrated dict returned by ``database.get_ira_strategy``."""
    if strategy is None:
        return None
    return {
        "id": strategy["id"],
        "name": strategy["name"],
        "slug": strategy["slug"],
        "risk_score": strategy["risk_score"],
        "source_filename": strategy["source_filename"],
        "created_at": strategy["created_at"],
        "updated_at": strategy["updated_at"],
        "categories": [
            {
                "id": category["id"],
                "name": category["name"],
                "allocation": category["allocation"],
                "holdings": [
                    {
                        "id": holding["id"],
                        "asset": holding["asset"],
                        "ticker": holding["ticker"],
                        "allocation_bps": holding["allocation_bps"],
                        "allocation": holding["allocation"],
                    }
                    for holding in category["holdings"]
                ],
            }
            for category in strategy["categories"]
        ],
        "holdings": [
            {
                "id": holding["id"],
                "category": holding["category"],
                "asset": holding["asset"],
                "ticker": holding["ticker"],
                "allocation_bps": holding["allocation_bps"],
                "allocation": holding["allocation"],
            }
            for holding in strategy["holdings"]
        ],
    }


def strategy_batch_summary(row):
    values = _values(row)
    return {
        "id": values.get("id"),
        "replacement_strategy_id": values.get("replacement_strategy_id"),
        "strategy_count": values.get("strategy_count"),
        "strategy_names": values.get("strategy_names"),
        "created_at": values.get("created_at"),
    }


def strategy_batch(batch):
    return {
        "id": batch["id"],
        "replacement_strategy_id": batch["replacement_strategy_id"],
        "created_at": batch["created_at"],
        "items": [
            {
                "id": item["id"],
                "name": item["name"],
                "source_filename": item["source_filename"],
                "holding_count": item["holding_count"],
                "categories": [
                    {
                        "name": category.name,
                        "holdings": [
                            {
                                "asset": holding.asset,
                                "ticker": holding.ticker,
                                "allocation_bps": holding.allocation_bps,
                            }
                            for holding in category.holdings
                        ],
                    }
                    for category in item["parsed"].categories
                ],
            }
            for item in batch["items"]
        ],
    }
