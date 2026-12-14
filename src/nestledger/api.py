"""JSON API for agents. Authenticated with a bearer token."""

from __future__ import annotations

import secrets
from datetime import date

from flask import (
    Blueprint,
    current_app,
    jsonify,
    request,
    send_file,
)
from werkzeug.exceptions import HTTPException
from werkzeug.utils import secure_filename

from . import database, serializers, services
from .openapi import OPENAPI

try:  # pragma: no cover - importlib metadata is available in normal installs
    from importlib.metadata import version as _package_version

    API_VERSION = _package_version("nestledger")
except Exception:  # pragma: no cover
    API_VERSION = "0.1.0"


api = Blueprint("api", __name__, url_prefix="/api")


def _error(code, message, status, details=None):
    payload = {"error": {"code": code, "message": message}}
    if details is not None:
        payload["error"]["details"] = details
    response = jsonify(payload)
    response.status_code = status
    if status == 401:
        response.headers["WWW-Authenticate"] = "Bearer"
    return response


@api.before_request
def require_token():
    if request.endpoint == "api.health":
        return None
    expected = (current_app.config.get("API_TOKEN") or "").strip()
    if not expected:
        return None
    header = request.headers.get("Authorization", "")
    scheme, _, provided = header.partition(" ")
    if scheme.lower() != "bearer" or not secrets.compare_digest(
        provided.strip(), expected
    ):
        return _error("unauthorized", "Missing or invalid API token", 401)
    return None


@api.errorhandler(services.ServiceError)
def handle_service_error(error):
    return _error(error.code, error.message, error.status_code, error.details)


@api.errorhandler(HTTPException)
def handle_http_error(error):
    code = (error.name or "error").lower().replace(" ", "_")
    return _error(code, error.description or "", error.code or 500)


@api.errorhandler(Exception)
def handle_unexpected_error(error):
    if current_app.config.get("TESTING"):
        raise error
    current_app.logger.exception("Unhandled API error")
    return _error("internal_error", "Internal server error", 500)


def _json(*, required=True):
    data = request.get_json(silent=True)
    if data is None:
        if required:
            raise services.ValidationError("Request body must be a JSON object")
        return {}
    if not isinstance(data, dict):
        raise services.ValidationError("Request body must be a JSON object")
    return data


def _int_arg(name):
    value = request.args.get(name)
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as error:
        raise services.ValidationError(f"{name} must be an integer") from error


def _bool_arg(name, default=False):
    value = request.args.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _date_arg(name):
    value = request.args.get(name)
    if not value:
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as error:
        raise services.ValidationError(f"{name} must use YYYY-MM-DD format") from error


def _upload_payload(result):
    if result["status"] in {"imported", "duplicate"}:
        detail = services.get_import(result["import_id"])
        return {
            "status": result["status"],
            "message": result.get("message"),
            "import": detail,
        }
    return {
        "filename": result.get("filename"),
        "status": "error",
        "message": result.get("message"),
    }


# ---------------------------------------------------------------------------
# Meta
# ---------------------------------------------------------------------------


@api.get("/health")
def health():
    return jsonify({"status": "ok", "version": API_VERSION})


@api.get("/")
def index():
    return jsonify(
        {
            "name": "NestLedger API",
            "version": "v1",
            "docs": "/api/openapi.json",
        }
    )


@api.get("/openapi.json")
def openapi_document():
    return jsonify(OPENAPI)


@api.get("/context")
def context():
    return jsonify(services.api_context())


# ---------------------------------------------------------------------------
# Statements and imports
# ---------------------------------------------------------------------------


@api.post("/statements")
def upload_statements():
    uploads = request.files.getlist("files") + request.files.getlist("file")
    uploads = [upload for upload in uploads if upload.filename]
    if not uploads:
        raise services.ValidationError("Upload a PDF using the 'file' or 'files' field")

    results = services.process_statement_files(uploads)
    if len(results) == 1:
        result = results[0]
        if result["status"] == "imported":
            return jsonify(_upload_payload(result)), 201
        if result["status"] == "duplicate":
            return jsonify(_upload_payload(result)), 200
        return _error(
            "invalid_statement", result.get("message") or "Import failed", 422
        )
    return jsonify({"results": [_upload_payload(result) for result in results]}), 207


@api.get("/imports")
def list_imports():
    status = request.args.get("status")
    return jsonify(
        services.list_imports(
            status,
            limit=_int_arg("limit"),
            offset=_int_arg("offset") or 0,
        )
    )


@api.get("/imports/<int:import_id>")
def get_import(import_id):
    return jsonify({"import": services.get_import(import_id)})


@api.get("/imports/<int:import_id>/transactions")
def get_import_transactions(import_id):
    services.get_import(import_id, with_transactions=False)
    return jsonify(
        services.list_transactions(
            import_id=import_id,
            include_excluded=True,
            limit=_int_arg("limit"),
            offset=_int_arg("offset") or 0,
        )
    )


@api.post("/imports/<int:import_id>/confirm")
def confirm_import(import_id):
    data = _json(required=False)
    card_name = data.get("card_name")
    if card_name is not None and not isinstance(card_name, str):
        raise services.ValidationError("card_name must be a string")
    return jsonify({"import": services.confirm_import(import_id, card_name)})


@api.patch("/imports/<int:import_id>")
def patch_import(import_id):
    data = _json()
    if "card_name" not in data:
        raise services.ValidationError("card_name is required")
    card_name = data.get("card_name")
    if card_name is not None and not isinstance(card_name, str):
        raise services.ValidationError("card_name must be a string")
    return jsonify({"import": services.update_import_card_name(import_id, card_name)})


@api.delete("/imports/<int:import_id>")
def delete_import(import_id):
    services.delete_import(import_id)
    return "", 204


@api.get("/imports/<int:import_id>/pdf")
def view_import_pdf(import_id):
    imported = database.get_import(import_id)
    if imported is None:
        raise services.NotFound("Import not found")
    try:
        path = services.statement_path(imported["content_sha256"])
    except ValueError as error:
        raise services.NotFound("Import not found") from error
    if not path.is_file():
        raise services.NotFound("Archived PDF not found")
    response = send_file(
        path,
        mimetype="application/pdf",
        as_attachment=False,
        download_name=secure_filename(imported["filename"]) or "statement.pdf",
        conditional=True,
    )
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


# ---------------------------------------------------------------------------
# Transactions
# ---------------------------------------------------------------------------


@api.get("/transactions")
def list_transactions():
    status = request.args.get("status")
    if status is not None and status not in {"draft", "confirmed"}:
        raise services.ValidationError("status must be 'draft' or 'confirmed'")
    posting_from = posting_to = None
    month = request.args.get("month")
    if month:
        start, next_start = services.month_bounds(month)
        posting_from = start.isoformat()
        posting_to = next_start.isoformat()
    return jsonify(
        services.list_transactions(
            status=status,
            import_id=_int_arg("import_id"),
            category_id=_int_arg("category_id"),
            include_excluded=_bool_arg("include_excluded", False),
            query=request.args.get("q") or None,
            card_name=request.args.get("card") or None,
            date_from=_date_arg("from"),
            date_to=_date_arg("to"),
            statement_posting_from=posting_from,
            statement_posting_to=posting_to,
            limit=_int_arg("limit"),
            offset=_int_arg("offset") or 0,
        )
    )


@api.get("/transactions/<int:transaction_id>")
def get_transaction(transaction_id):
    return jsonify({"transaction": services.get_transaction(transaction_id)})


@api.patch("/transactions/<int:transaction_id>")
def patch_transaction(transaction_id):
    data = _json()
    return jsonify({"transaction": services.update_transaction(transaction_id, data)})


@api.post("/transactions/bulk-categorize")
def bulk_categorize():
    data = _json()
    assignments = data.get("assignments")
    save_rule = bool(data.get("save_rule", False))
    return jsonify(services.bulk_categorize(assignments, save_rule=save_rule))


# ---------------------------------------------------------------------------
# Categories
# ---------------------------------------------------------------------------


@api.get("/categories")
def list_categories():
    return jsonify(
        {
            "categories": [
                serializers.category_dict(row) for row in database.list_categories()
            ]
        }
    )


@api.post("/categories")
def create_category():
    data = _json()
    return jsonify({"category": services.create_category(data.get("name"))}), 201


@api.get("/categories/<int:category_id>")
def get_category(category_id):
    row = database.get_category(category_id)
    if row is None:
        raise services.NotFound("Category not found")
    return jsonify({"category": serializers.category_dict(row)})


@api.patch("/categories/<int:category_id>")
def rename_category(category_id):
    data = _json()
    return jsonify(
        {"category": services.rename_category(category_id, data.get("name"))}
    )


@api.delete("/categories/<int:category_id>")
def delete_category(category_id):
    services.delete_category(category_id)
    return "", 204


# ---------------------------------------------------------------------------
# Merchant filters
# ---------------------------------------------------------------------------


@api.get("/filters")
def list_filters():
    return jsonify(
        {"filters": [serializers.filter_dict(row) for row in database.list_filters()]}
    )


@api.post("/filters")
def create_filter():
    data = _json()
    result = services.save_filter(
        data.get("pattern", ""),
        data.get("match_type", "contains"),
        data.get("category_id"),
        bool(data.get("excluded", False)),
    )
    return jsonify(result), 201


@api.patch("/filters/<int:filter_id>")
def update_filter(filter_id):
    data = _json()
    return jsonify(
        services.update_filter(
            filter_id,
            apply=bool(data.pop("apply", False)),
            **data,
        )
    )


@api.delete("/filters/<int:filter_id>")
def delete_filter(filter_id):
    if not services.delete_filter(filter_id):
        raise services.NotFound("Filter not found")
    return "", 204


# ---------------------------------------------------------------------------
# Spending
# ---------------------------------------------------------------------------


@api.get("/spending/summary")
def spending_summary():
    return jsonify(
        services.spending_summary(
            request.args.get("month") or None,
            card_name=request.args.get("card") or None,
            category_id=_int_arg("category_id"),
            import_id=_int_arg("import_id"),
            date_from=_date_arg("from"),
            date_to=_date_arg("to"),
            include_excluded=_bool_arg("include_excluded", False),
        )
    )


# ---------------------------------------------------------------------------
# IRA strategies
# ---------------------------------------------------------------------------


@api.get("/strategies")
def list_strategies():
    return jsonify(
        {
            "strategies": [
                serializers.strategy_summary(row)
                for row in database.list_ira_strategies()
            ]
        }
    )


@api.post("/strategies")
def create_strategy():
    return jsonify({"strategy": services.create_strategy_from_json(_json())}), 201


@api.get("/strategies/imports")
def list_strategy_imports():
    return jsonify({"batches": services.list_strategy_batches()})


@api.post("/strategies/import")
def import_strategies():
    uploads = request.files.getlist("files") + request.files.getlist("file")
    uploads = [upload for upload in uploads if upload.filename]
    if not uploads:
        raise services.ValidationError("Upload a CSV using the 'file' or 'files' field")
    replace = request.args.get("replace")
    if replace not in (None, ""):
        try:
            replace = int(replace)
        except ValueError as error:
            raise services.ValidationError("replace must be a strategy id") from error
    else:
        replace = None
    return jsonify(
        {"batch": services.import_strategy_files(uploads, replacement_id=replace)}
    ), 201


@api.get("/strategies/imports/<int:batch_id>")
def get_strategy_import(batch_id):
    return jsonify({"batch": services.get_strategy_batch(batch_id)})


@api.post("/strategies/imports/<int:batch_id>/confirm")
def confirm_strategy_import(batch_id):
    data = _json()
    risk_scores = data.get("risk_scores")
    if not isinstance(risk_scores, list):
        raise services.ValidationError("risk_scores must be an array")
    return jsonify(
        {"strategies": services.confirm_strategy_batch(batch_id, risk_scores)}
    )


@api.delete("/strategies/imports/<int:batch_id>")
def delete_strategy_import(batch_id):
    services.delete_strategy_batch(batch_id)
    return "", 204


@api.get("/strategies/<ref>")
def get_strategy(ref):
    return jsonify(
        {"strategy": serializers.strategy_dict(services.resolve_strategy(ref))}
    )


@api.put("/strategies/<ref>")
def replace_strategy(ref):
    return jsonify({"strategy": services.replace_strategy(ref, _json())})


@api.delete("/strategies/<ref>")
def delete_strategy(ref):
    services.delete_strategy(ref)
    return "", 204
