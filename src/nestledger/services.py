"""Application services shared by the HTML views and the JSON API.

The modules in this package are deliberately transport-agnostic: both
``app.py`` (forms) and ``api.py`` (JSON) call the functions below so that
validation and persistence rules cannot drift apart.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import tempfile
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

from flask import current_app
from werkzeug.utils import secure_filename

from . import database, serializers
from .statement_import import (
    StatementImportError,
    extract_pdf_text,
    normalize_merchant,
    parse_statement,
)
from .strategy_import import (
    MAX_FILE_SIZE,
    ParsedCategory,
    ParsedHolding,
    ParsedStrategy,
    StrategyImportError,
    parse_strategy_csv,
)


class ServiceError(Exception):
    """Base class for failures that adapters translate into a response."""

    status_code = 500
    code = "service_error"

    def __init__(self, message, details=None):
        super().__init__(message)
        self.message = message
        self.details = details


class ValidationError(ServiceError):
    status_code = 422
    code = "validation_error"


class NotFound(ServiceError):
    status_code = 404
    code = "not_found"


class Conflict(ServiceError):
    status_code = 409
    code = "conflict"


class StrategyConflict(Conflict):
    """A new strategy collides with an existing one that can be replaced."""

    def __init__(self, strategy_id, message, details=None):
        super().__init__(message, details)
        self.strategy_id = strategy_id


# ---------------------------------------------------------------------------
# Statement storage
# ---------------------------------------------------------------------------


def statements_dir():
    directory = Path(current_app.config["STATEMENTS_DIR"])
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    directory.chmod(0o700)
    return directory


def statement_path(content_sha256):
    if len(content_sha256) != 64 or any(
        character not in "0123456789abcdef" for character in content_sha256
    ):
        raise ValueError("Invalid statement identifier")
    return statements_dir() / f"{content_sha256}.pdf"


def archive_statement(content, content_sha256):
    destination = statement_path(content_sha256)
    staged_path = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=destination.parent,
            prefix=f".{content_sha256}.",
            suffix=".tmp",
            delete=False,
        ) as staged:
            staged_path = Path(staged.name)
            staged.write(content)
        staged_path.chmod(0o600)
        os.replace(staged_path, destination)
        destination.chmod(0o600)
        return destination
    finally:
        if staged_path is not None:
            staged_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Money and merchant filters
# ---------------------------------------------------------------------------


def parse_cents(value):
    if isinstance(value, bool):
        raise ValidationError("Enter a valid dollar amount")
    if isinstance(value, int):
        return value
    if isinstance(value, Decimal):
        amount = value
    else:
        cleaned = str(value or "").strip().replace("$", "").replace(",", "")
        if not cleaned:
            raise ValidationError("Enter a valid dollar amount")
        try:
            amount = Decimal(cleaned)
        except InvalidOperation as error:
            raise ValidationError("Enter a valid dollar amount") from error
    if not amount.is_finite():
        raise ValidationError("Enter a valid dollar amount")
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def apply_filters(merchant, filters):
    normalized = normalize_merchant(merchant).casefold()
    category_id = None
    excluded = False
    for item in filters:
        matches = (
            normalized == item["pattern"].casefold()
            if item["match_type"] == "exact"
            else item["pattern"].casefold() in normalized
        )
        if not matches:
            continue
        if category_id is None and item["category_id"] is not None:
            category_id = item["category_id"]
        excluded = excluded or bool(item["excluded"])
    return normalized, category_id, excluded


# ---------------------------------------------------------------------------
# Statement imports
# ---------------------------------------------------------------------------


def process_statement_upload(upload):
    filename = secure_filename(upload.filename) or "statement.pdf"
    if not filename.lower().endswith(".pdf"):
        return {
            "filename": filename,
            "status": "error",
            "message": "Statement files must use the .pdf extension.",
        }

    temp_path = None
    archived_path = None
    import_created = False
    try:
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as temporary:
            temp_path = Path(temporary.name)
            upload.save(temporary)
        file_size = temp_path.stat().st_size
        if file_size > current_app.config["MAX_PDF_SIZE"]:
            raise StatementImportError(
                "The PDF is larger than the 16 MB per-file limit."
            )

        content = temp_path.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        duplicate = database.get_import_by_hash(digest)
        if duplicate:
            return {
                "filename": filename,
                "status": "duplicate",
                "message": "This exact statement has already been imported.",
                "import_id": duplicate["id"],
            }

        extraction = extract_pdf_text(temp_path)
        parsed = parse_statement(extraction.text, extraction.method)
        filters = database.list_filters()
        transaction_rows = []
        for source_row, transaction in enumerate(parsed.transactions):
            merchant = transaction.merchant or transaction.description
            normalized, category_id, excluded = apply_filters(merchant, filters)
            amount_cents = 0
            needs_review = (
                transaction.needs_review
                or transaction.amount is None
                or (category_id is None and not excluded)
            )
            if transaction.amount is not None:
                amount_cents = int(
                    (transaction.amount * 100).quantize(
                        Decimal("1"), rounding=ROUND_HALF_UP
                    )
                )
            transaction_rows.append(
                {
                    "source_row": source_row,
                    "transaction_date": (
                        transaction.transaction_date.isoformat()
                        if transaction.transaction_date
                        else None
                    ),
                    "original_description": transaction.description,
                    "merchant": merchant,
                    "normalized_merchant": normalized,
                    "amount_cents": amount_cents,
                    "category_id": category_id,
                    "excluded": excluded,
                    "needs_review": needs_review,
                }
            )
        archived_path = archive_statement(content, digest)
        import_id = database.create_import(
            digest,
            filename,
            transaction_rows,
            issuer=parsed.issuer,
            statement_start=(
                parsed.period_start.isoformat() if parsed.period_start else None
            ),
            statement_end=parsed.period_end.isoformat() if parsed.period_end else None,
            statement_posting_date=(
                parsed.closing_date.isoformat() if parsed.closing_date else None
            ),
            extraction_method=extraction.method,
            warnings=parsed.warnings,
        )
        import_created = True
        return {
            "filename": filename,
            "status": "imported",
            "message": f"Found {len(transaction_rows)} transactions.",
            "import_id": import_id,
            "issuer": parsed.issuer,
            "transaction_count": len(transaction_rows),
        }
    except (StatementImportError, OSError, sqlite3.Error) as error:
        if archived_path is not None and not import_created:
            archived_path.unlink(missing_ok=True)
        return {"filename": filename, "status": "error", "message": str(error)}
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def process_statement_files(uploads):
    return [process_statement_upload(upload) for upload in uploads]


def _paginate(rows, limit, offset):
    total = len(rows)
    try:
        limit = 200 if limit is None else max(1, min(int(limit), 1000))
        offset = 0 if offset is None else max(0, int(offset))
    except (TypeError, ValueError) as error:
        raise ValidationError("limit and offset must be integers") from error
    page = rows[offset : offset + limit]
    return page, {
        "count": len(page),
        "limit": limit,
        "offset": offset,
        "total": total,
    }


def get_import(import_id, *, with_transactions=True):
    row = database.get_import(import_id)
    if row is None:
        raise NotFound("Import not found")
    transactions = (
        database.list_transactions(import_id=import_id) if with_transactions else None
    )
    return serializers.import_dict(row, transactions)


def list_imports(status=None, *, limit=None, offset=0):
    if status is not None and status not in {"draft", "confirmed"}:
        raise ValidationError("status must be 'draft' or 'confirmed'")
    rows = database.list_imports(status)
    page, meta = _paginate(rows, limit, offset)
    return {
        "imports": [serializers.import_dict(row) for row in page],
        "meta": meta,
    }


def confirm_import(import_id, card_name=None):
    imported = database.get_import(import_id)
    if imported is None:
        raise NotFound("Import not found")
    name = (card_name if card_name is not None else imported["card_name"] or "").strip()
    if not name:
        raise ValidationError("Enter a card name before confirming the statement.")
    transactions = database.list_transactions(import_id=import_id)
    uncategorized = [
        transaction["id"]
        for transaction in transactions
        if transaction["category_id"] is None and not transaction["excluded"]
    ]
    if uncategorized:
        raise Conflict(
            "Some transactions need a category or must be excluded before confirming.",
            details={"transaction_ids": uncategorized},
        )
    db = database.get_db()
    with db:
        db.execute(
            """UPDATE imports SET card_name = ?, updated_at = CURRENT_TIMESTAMP
               WHERE id = ?""",
            (name, import_id),
        )
        db.execute(
            """UPDATE transactions SET needs_review = 0, updated_at = CURRENT_TIMESTAMP
               WHERE import_id = ?""",
            (import_id,),
        )
    if imported["status"] == "draft":
        database.confirm_import(import_id)
    return get_import(import_id)


def delete_import(import_id):
    imported = database.get_import(import_id)
    if imported is None:
        raise NotFound("Import not found")
    try:
        statement_path(imported["content_sha256"]).unlink(missing_ok=True)
    except (OSError, ValueError) as error:
        raise Conflict(
            "The archived PDF could not be deleted; the import was kept."
        ) from error
    database.delete_import(import_id)


def update_import_card_name(import_id, card_name):
    imported = database.get_import(import_id)
    if imported is None:
        raise NotFound("Import not found")
    name = (card_name or "").strip()
    db = database.get_db()
    with db:
        db.execute(
            """UPDATE imports SET card_name = ?, updated_at = CURRENT_TIMESTAMP
               WHERE id = ?""",
            (name or None, import_id),
        )
    return get_import(import_id)


# ---------------------------------------------------------------------------
# Transactions
# ---------------------------------------------------------------------------


def _resolve_category(value):
    if value is None:
        return None
    try:
        category_id = int(value)
    except (TypeError, ValueError):
        row = database.get_category_by_name(str(value))
        if row is None:
            raise ValidationError(f"Unknown category: {value}")
        return row["id"]
    if database.get_category(category_id) is None:
        raise ValidationError("Choose a valid category")
    return category_id


def _coerce_cents(value):
    if isinstance(value, bool):
        raise ValidationError("amount_cents must be an integer")
    if isinstance(value, float):
        if not value.is_integer():
            raise ValidationError("amount_cents must be an integer")
        return int(value)
    try:
        return int(value)
    except (TypeError, ValueError) as error:
        raise ValidationError("amount_cents must be an integer") from error


def _prepare_transaction_update(row, changes):
    data = dict(changes)
    save_rule = bool(data.pop("save_rule", False))

    if "category" in data:
        if "category_id" in data:
            raise ValidationError("Provide category or category_id, not both")
        data["category_id"] = _resolve_category(data.pop("category"))
    elif "category_id" in data:
        data["category_id"] = _resolve_category(data["category_id"])

    allowed = {
        "category_id",
        "merchant",
        "amount_cents",
        "amount",
        "transaction_date",
        "excluded",
        "needs_review",
    }
    unknown = data.keys() - allowed
    if unknown:
        raise ValidationError(
            f"unsupported transaction fields: {', '.join(sorted(unknown))}"
        )

    updates = {}
    if "merchant" in data:
        merchant = str(data["merchant"] or "").strip()
        if not merchant:
            raise ValidationError("Merchant is required")
        updates["merchant"] = merchant
        updates["normalized_merchant"] = normalize_merchant(merchant).casefold()
    if "transaction_date" in data:
        try:
            updates["transaction_date"] = date.fromisoformat(
                str(data["transaction_date"])
            ).isoformat()
        except (TypeError, ValueError) as error:
            raise ValidationError("Enter a valid date") from error
    if "amount_cents" in data:
        updates["amount_cents"] = _coerce_cents(data["amount_cents"])
    elif "amount" in data:
        updates["amount_cents"] = parse_cents(data["amount"])
    if "category_id" in data:
        updates["category_id"] = data["category_id"]
    if "excluded" in data:
        updates["excluded"] = bool(data["excluded"])
    if "needs_review" in data:
        updates["needs_review"] = bool(data["needs_review"])

    merchant = updates.get("merchant", row["merchant"])
    category_id = updates.get("category_id", row["category_id"])
    excluded = updates.get("excluded", bool(row["excluded"]))
    if not str(merchant or "").strip():
        raise ValidationError("Merchant is required")
    if category_id is None and not excluded:
        raise ValidationError("Choose a category or exclude the transaction")

    updates.setdefault("needs_review", 0)
    pattern = updates.get("normalized_merchant", row["normalized_merchant"])
    return updates, save_rule, pattern, category_id, excluded


def _apply_transaction_update(
    db, transaction_id, updates, save_rule, pattern, category_id, excluded
):
    if updates:
        assignments = ", ".join(f"{field} = ?" for field in updates)
        db.execute(
            f"""UPDATE transactions SET {assignments},
                       updated_at = CURRENT_TIMESTAMP
                WHERE id = ?""",
            (*updates.values(), transaction_id),
        )
    if save_rule and pattern:
        db.execute(
            """INSERT INTO merchant_rules(
                   pattern, match_type, category_id, excluded
               ) VALUES (?, 'exact', ?, ?)
               ON CONFLICT(pattern, match_type) DO UPDATE SET
                   category_id = excluded.category_id,
                   excluded = excluded.excluded,
                   updated_at = CURRENT_TIMESTAMP""",
            (pattern, category_id, excluded),
        )


def update_transaction(transaction_id, changes, *, save_rule=False):
    row = database.get_transaction(transaction_id)
    if row is None:
        raise NotFound("Transaction not found")
    prepared = dict(changes)
    if save_rule:
        prepared["save_rule"] = True
    updates, save, pattern, category_id, excluded = _prepare_transaction_update(
        row, prepared
    )
    db = database.get_db()
    with db:
        _apply_transaction_update(
            db, transaction_id, updates, save, pattern, category_id, excluded
        )
    return serializers.transaction_dict(database.get_transaction_detail(transaction_id))


def list_transactions(*, limit=None, offset=0, **filters):
    rows = database.list_transactions(**filters)
    page, meta = _paginate(rows, limit, offset)
    return {
        "transactions": [serializers.transaction_dict(row) for row in page],
        "meta": meta,
    }


def get_transaction(transaction_id):
    row = database.get_transaction_detail(transaction_id)
    if row is None:
        raise NotFound("Transaction not found")
    return serializers.transaction_dict(row)


def bulk_categorize(assignments, *, save_rule=False):
    if not isinstance(assignments, list) or not assignments:
        raise ValidationError("assignments must be a non-empty list")

    prepared = []
    invalid = []
    for index, assignment in enumerate(assignments):
        if not isinstance(assignment, dict):
            invalid.append({"index": index, "message": "assignment must be an object"})
            continue
        try:
            transaction_id = int(assignment.get("transaction_id"))
        except (TypeError, ValueError):
            invalid.append(
                {"index": index, "message": "transaction_id must be an integer"}
            )
            continue
        row = database.get_transaction(transaction_id)
        if row is None:
            invalid.append(
                {
                    "index": index,
                    "transaction_id": transaction_id,
                    "message": "transaction not found",
                }
            )
            continue
        changes = {
            key: value for key, value in assignment.items() if key != "transaction_id"
        }
        if save_rule:
            changes["save_rule"] = True
        try:
            updates, save, pattern, category_id, excluded = _prepare_transaction_update(
                row, changes
            )
        except ValidationError as error:
            invalid.append(
                {
                    "index": index,
                    "transaction_id": transaction_id,
                    "message": error.message,
                }
            )
            continue
        prepared.append((transaction_id, updates, save, pattern, category_id, excluded))

    if invalid:
        raise ValidationError(
            "Some assignments are invalid", details={"invalid": invalid}
        )

    db = database.get_db()
    with db:
        for transaction_id, updates, save, pattern, category_id, excluded in prepared:
            _apply_transaction_update(
                db, transaction_id, updates, save, pattern, category_id, excluded
            )

    return {
        "updated": len(prepared),
        "transactions": [
            serializers.transaction_dict(database.get_transaction_detail(item[0]))
            for item in prepared
        ],
    }


# ---------------------------------------------------------------------------
# Categories
# ---------------------------------------------------------------------------


def create_category(name):
    name = (name or "").strip()
    if not name:
        raise ValidationError("Enter a category name.")
    try:
        category_id = database.create_category(name)
    except sqlite3.IntegrityError as error:
        raise Conflict("That category already exists.") from error
    return serializers.category_dict(database.get_category(category_id))


def rename_category(category_id, name):
    name = (name or "").strip()
    if not name:
        raise ValidationError("Enter a category name.")
    try:
        if not database.update_category(category_id, name):
            raise NotFound("Category not found")
    except sqlite3.IntegrityError as error:
        raise Conflict("That category already exists.") from error
    return serializers.category_dict(database.get_category(category_id))


def delete_category(category_id):
    if not database.delete_category(category_id):
        raise NotFound("Category not found")


# ---------------------------------------------------------------------------
# Merchant filters
# ---------------------------------------------------------------------------


def _filter_condition(match_type):
    return (
        "normalized_merchant = ?"
        if match_type == "exact"
        else "instr(normalized_merchant, ?) > 0"
    )


def _apply_filter_to_existing(db, pattern, match_type):
    rows = db.execute(
        f"""SELECT id, merchant, category_id, excluded FROM transactions
            WHERE {_filter_condition(match_type)}""",
        (pattern,),
    ).fetchall()
    filters = database.list_filters()
    for transaction in rows:
        _normalized, filtered_category, filtered_excluded = apply_filters(
            transaction["merchant"], filters
        )
        db.execute(
            """UPDATE transactions SET
                       category_id = COALESCE(?, category_id),
                       excluded = ?, needs_review = 0,
                       updated_at = CURRENT_TIMESTAMP
               WHERE id = ?""",
            (
                filtered_category,
                bool(transaction["excluded"]) or filtered_excluded,
                transaction["id"],
            ),
        )
    return len(rows)


def save_filter(pattern, match_type, category_id=None, excluded=False, *, apply=True):
    pattern = normalize_merchant(pattern or "").casefold()
    if match_type not in {"exact", "contains"}:
        raise ValidationError(
            "Enter a pattern and choose a category, exclusion, or both."
        )
    if category_id is not None:
        category_id = _resolve_category(category_id)
    if not pattern or (category_id is None and not excluded):
        raise ValidationError(
            "Enter a pattern and choose a category, exclusion, or both."
        )

    db = database.get_db()
    matched = 0
    with db:
        db.execute(
            """INSERT INTO merchant_rules(
                   pattern, match_type, category_id, excluded
               ) VALUES (?, ?, ?, ?)
               ON CONFLICT(pattern, match_type) DO UPDATE SET
                   category_id = excluded.category_id,
                   excluded = excluded.excluded,
                   updated_at = CURRENT_TIMESTAMP""",
            (pattern, match_type, category_id, bool(excluded)),
        )
        if apply:
            matched = _apply_filter_to_existing(db, pattern, match_type)
    row = database.get_filter_by_pattern(pattern, match_type)
    return {"filter": serializers.filter_dict(row), "matched_transactions": matched}


def update_filter(filter_id, *, apply=False, **fields):
    row = database.get_filter(filter_id)
    if row is None:
        raise NotFound("Filter not found")
    pattern = normalize_merchant(fields.get("pattern", row["pattern"]) or "").casefold()
    match_type = fields.get("match_type", row["match_type"])
    category_id = fields.get("category_id", row["category_id"])
    excluded = fields.get("excluded", bool(row["excluded"]))
    if match_type not in {"exact", "contains"}:
        raise ValidationError(
            "Enter a pattern and choose a category, exclusion, or both."
        )
    if category_id is not None:
        category_id = _resolve_category(category_id)
    if not pattern or (category_id is None and not excluded):
        raise ValidationError(
            "Enter a pattern and choose a category, exclusion, or both."
        )

    db = database.get_db()
    matched = 0
    with db:
        database.update_filter(
            filter_id,
            pattern=pattern,
            match_type=match_type,
            category_id=category_id,
            excluded=bool(excluded),
        )
        if apply:
            matched = _apply_filter_to_existing(db, pattern, match_type)
    return {
        "filter": serializers.filter_dict(database.get_filter(filter_id)),
        "matched_transactions": matched,
    }


def delete_filter(filter_id):
    return database.delete_filter(filter_id)


# ---------------------------------------------------------------------------
# Spending summary and context
# ---------------------------------------------------------------------------


def month_bounds(month=None, *, fallback=False):
    today = date.today()
    if month:
        try:
            start = date.fromisoformat(f"{month}-01")
        except (TypeError, ValueError) as error:
            if fallback:
                start = today.replace(day=1)
            else:
                raise ValidationError("month must use YYYY-MM format") from error
    else:
        start = today.replace(day=1)
    next_start = (
        date(start.year + 1, 1, 1)
        if start.month == 12
        else date(start.year, start.month + 1, 1)
    )
    return start, next_start


def spending_summary(
    month=None,
    *,
    card_name=None,
    category_id=None,
    import_id=None,
    date_from=None,
    date_to=None,
    include_excluded=False,
):
    start, next_start = month_bounds(month)
    rows = database.transaction_summary(
        status="confirmed",
        include_excluded=include_excluded,
        statement_posting_from=start.isoformat(),
        statement_posting_to=next_start.isoformat(),
        category_id=category_id,
        card_name=card_name,
        import_id=import_id,
        date_from=date_from,
        date_to=date_to,
    )
    categories = [serializers.summary_row(row) for row in rows]
    return {
        "month": start.strftime("%Y-%m"),
        "statement_posting_from": start.isoformat(),
        "statement_posting_to": next_start.isoformat(),
        "total_cents": sum(row["amount_cents"] or 0 for row in rows),
        "transaction_count": sum(row["transaction_count"] or 0 for row in rows),
        "categories": categories,
    }


def api_context():
    today = date.today()
    return {
        "categories": [
            serializers.category_dict(row) for row in database.list_categories()
        ],
        "cards": database.list_card_names(),
        "months": database.list_statement_months(),
        "current_month": today.strftime("%Y-%m"),
    }


# ---------------------------------------------------------------------------
# IRA strategies
# ---------------------------------------------------------------------------


def slug_for_strategy(name, reserved=()):
    base = secure_filename(name).lower().replace("_", "-").strip("-") or "strategy"
    slug = base[:100]
    suffix = 2
    reserved = set(reserved)
    while database.ira_strategy_slug_exists(slug) or slug in reserved:
        addition = f"-{suffix}"
        slug = base[: 100 - len(addition)] + addition
        suffix += 1
    return slug


def resolve_strategy(ref):
    if isinstance(ref, int) or (isinstance(ref, str) and ref.isdigit()):
        strategy = database.get_ira_strategy(int(ref))
    else:
        strategy = database.get_ira_strategy_by_slug(str(ref))
    if strategy is None:
        raise NotFound("Strategy not found")
    return strategy


def _parse_bps(value):
    if isinstance(value, bool):
        raise ValidationError("allocation_bps must be an integer")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not value.is_integer():
            raise ValidationError("allocation_bps must be an integer")
        return int(value)
    try:
        return int(value)
    except (TypeError, ValueError) as error:
        raise ValidationError("allocation_bps must be an integer") from error


def _holding_from_payload(holding):
    if not isinstance(holding, dict):
        raise ValidationError("Each holding must be an object")
    asset = str(holding.get("asset") or "").strip()
    ticker = str(holding.get("ticker") or "").strip()
    if "allocation_bps" in holding:
        allocation_bps = _parse_bps(holding["allocation_bps"])
    elif "allocation" in holding:
        allocation_bps = parse_cents(holding["allocation"])
    else:
        raise ValidationError("Each holding requires allocation_bps")
    return ParsedHolding(asset, ticker, allocation_bps)


def _parse_strategy_payload(payload):
    if not isinstance(payload, dict):
        raise ValidationError("Strategy payload must be a JSON object")
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValidationError("Strategy name is required")
    try:
        risk_score = int(payload.get("risk_score", 5))
    except (TypeError, ValueError) as error:
        raise ValidationError(
            "Risk score must be a whole number from 1 to 10"
        ) from error
    if not 1 <= risk_score <= 10:
        raise ValidationError("Risk score must be a whole number from 1 to 10")

    categories_payload = payload.get("categories")
    if categories_payload is None and "holdings" in payload:
        grouped = {}
        order = []
        for holding in payload["holdings"]:
            if not isinstance(holding, dict):
                raise ValidationError("Each holding must be an object")
            category_name = str(holding.get("category") or "").strip()
            if not category_name:
                raise ValidationError("Each holding requires a category")
            if category_name not in grouped:
                grouped[category_name] = []
                order.append(category_name)
            grouped[category_name].append(_holding_from_payload(holding))
        categories_payload = [
            {"name": category_name, "holdings": grouped[category_name]}
            for category_name in order
        ]

    if not isinstance(categories_payload, list) or not categories_payload:
        raise ValidationError("Strategy requires at least one category")

    categories = []
    for category in categories_payload:
        if not isinstance(category, dict):
            raise ValidationError("Each category must be an object")
        category_name = str(category.get("name") or "").strip()
        holdings_payload = category.get("holdings")
        if not isinstance(holdings_payload, list) or not holdings_payload:
            raise ValidationError("Each category requires at least one holding")
        categories.append(
            ParsedCategory(
                category_name,
                tuple(_holding_from_payload(h) for h in holdings_payload),
            )
        )
    return ParsedStrategy(name, tuple(categories)), risk_score


def create_strategy_from_json(payload):
    parsed, risk_score = _parse_strategy_payload(payload)
    if database.get_ira_strategy_by_name(parsed.name):
        raise Conflict("A strategy with that name already exists.")
    try:
        strategy_id = database.create_ira_strategy(
            parsed,
            slug_for_strategy(parsed.name),
            source_filename=None,
            risk_score=risk_score,
        )
    except ValueError as error:
        raise ValidationError(str(error)) from error
    except sqlite3.IntegrityError as error:
        raise Conflict("That strategy name is already in use.") from error
    return serializers.strategy_dict(database.get_ira_strategy(strategy_id))


def replace_strategy(ref, payload):
    strategy = resolve_strategy(ref)
    parsed, risk_score = _parse_strategy_payload(payload)
    try:
        updated = database.replace_ira_strategy(
            strategy["id"], parsed, risk_score=risk_score
        )
    except ValueError as error:
        raise ValidationError(str(error)) from error
    except sqlite3.IntegrityError as error:
        raise Conflict("That strategy name is already in use.") from error
    if not updated:
        raise NotFound("Strategy not found")
    return serializers.strategy_dict(database.get_ira_strategy(strategy["id"]))


def delete_strategy(ref):
    strategy = resolve_strategy(ref)
    if not database.delete_ira_strategy(strategy["id"]):
        raise NotFound("Strategy not found")


def import_strategy_files(uploads, *, replacement_id=None):
    replacement = None
    if replacement_id is not None:
        replacement = database.get_ira_strategy(replacement_id)
        if replacement is None:
            raise NotFound("Strategy not found")

    pending = []
    for uploaded in uploads:
        filename = secure_filename(uploaded.filename) or "strategy.csv"
        content = uploaded.stream.read(MAX_FILE_SIZE + 1)
        try:
            pending.append((parse_strategy_csv(content, filename), filename))
        except StrategyImportError as error:
            raise ValidationError(str(error)) from error

    if not pending:
        raise ValidationError("Choose a strategy CSV to import.")
    if replacement is not None:
        if len(pending) != 1:
            raise ValidationError("Choose one strategy CSV when replacing a strategy.")
        if pending[0][0].name.casefold() != replacement["name"].casefold():
            raise ValidationError(
                "The CSV strategy name must match the strategy being replaced"
            )

    names = [parsed.name.casefold() for parsed, _ in pending]
    if len(names) != len(set(names)):
        raise ValidationError("Each CSV in a batch must contain a different strategy")

    if replacement is None:
        conflicts = [
            conflict
            for conflict in (
                database.get_ira_strategy_by_name(parsed.name) for parsed, _ in pending
            )
            if conflict is not None
        ]
        if len(pending) == 1 and conflicts:
            raise StrategyConflict(
                conflicts[0]["id"],
                "A strategy with that name exists. Review and confirm replacement.",
            )
        if conflicts:
            names_text = ", ".join(conflict["name"] for conflict in conflicts)
            raise ValidationError(
                f"These strategies already exist: {names_text}. "
                "Import or replace them separately."
            )

    batch_id = database.create_ira_strategy_import_batch(
        pending,
        replacement_strategy_id=replacement["id"] if replacement else None,
    )
    return serializers.strategy_batch(database.get_ira_strategy_import_batch(batch_id))


def list_strategy_batches():
    return [
        serializers.strategy_batch_summary(row)
        for row in database.list_ira_strategy_import_batches()
    ]


def get_strategy_batch(batch_id):
    batch = database.get_ira_strategy_import_batch(batch_id)
    if batch is None:
        raise NotFound("Strategy import batch not found")
    return serializers.strategy_batch(batch)


def confirm_strategy_batch(batch_id, risk_scores):
    batch = database.get_ira_strategy_import_batch(batch_id)
    if batch is None:
        raise NotFound("Strategy import batch not found")
    if len(risk_scores) != len(batch["items"]):
        raise ValidationError("Choose a risk score for each strategy CSV")
    try:
        risk_scores = [int(score) for score in risk_scores]
    except (TypeError, ValueError) as error:
        raise ValidationError(
            "Risk scores must be whole numbers from 1 to 10"
        ) from error
    if any(not 1 <= score <= 10 for score in risk_scores):
        raise ValidationError("Risk scores must be whole numbers from 1 to 10")

    if batch["replacement_strategy_id"] is None:
        conflicts = [
            conflict
            for conflict in (
                database.get_ira_strategy_by_name(item["name"])
                for item in batch["items"]
            )
            if conflict is not None
        ]
        if conflicts:
            names_text = ", ".join(conflict["name"] for conflict in conflicts)
            raise ValidationError(
                f"These strategies now exist: {names_text}. Cancel this draft and "
                "replace them separately."
            )

    reserved = set()
    strategies = []
    for item, risk_score in zip(batch["items"], risk_scores):
        slug = ""
        if batch["replacement_strategy_id"] is None:
            slug = slug_for_strategy(item["name"], reserved)
            reserved.add(slug)
        strategies.append(
            (
                item["id"],
                item["parsed"],
                slug,
                item["source_filename"],
                risk_score,
            )
        )

    try:
        database.confirm_ira_strategy_import_batch(batch_id, strategies)
    except ValueError as error:
        raise ValidationError(str(error)) from error
    except sqlite3.IntegrityError as error:
        raise Conflict(
            "A strategy in this draft conflicts with an existing strategy."
        ) from error

    created = []
    for item in batch["items"]:
        summary_row = database.get_ira_strategy_by_name(item["name"])
        if summary_row is not None:
            created.append(
                serializers.strategy_dict(database.get_ira_strategy(summary_row["id"]))
            )
    return created


def delete_strategy_batch(batch_id):
    if not database.delete_ira_strategy_import_batch(batch_id):
        raise NotFound("Strategy import batch not found")
