"""HTML shells. All mutations go through the JSON API in ``api.py``.

The browser UI is a thin client over ``/api`` (see ``static/api.js``):
every create/update/delete is a ``fetch()`` to the same endpoints agents
use. Flask here only renders read-only shells and serves the SPA assets.
"""

import json
import os
import secrets
import shutil
from decimal import Decimal
from pathlib import Path

from flask import (
    Flask,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from werkzeug.exceptions import RequestEntityTooLarge

from dotenv import load_dotenv

from . import database, services
from .api import api


PROJECT_ROOT = Path(os.environ.get("NESTLEDGER_ROOT", Path.cwd())).resolve()
load_dotenv(PROJECT_ROOT / ".env")

app = Flask(__name__, instance_path=str(PROJECT_ROOT / "data"))
app.config.from_mapping(
    DATABASE=str(Path(app.instance_path) / "nestledger.db"),
    STATEMENTS_DIR=str(Path(app.instance_path) / "statements"),
    MAX_CONTENT_LENGTH=128 * 1024 * 1024,
    MAX_PDF_SIZE=16 * 1024 * 1024,
    SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
    API_TOKEN=(os.environ.get("NESTLEDGER_API_TOKEN") or "").strip() or None,
)
database.init_app(app)
app.register_blueprint(api)


@app.template_filter("money")
def format_money(cents):
    amount = Decimal(int(cents or 0)) / 100
    sign = "-" if amount < 0 else ""
    return f"{sign}${abs(amount):,.2f}"


@app.get("/")
def index():
    return redirect(url_for("ira_analyzer"))


@app.get("/ira/analyzer")
def ira_analyzer():
    available = database.list_ira_strategies()
    if available:
        return redirect(url_for("strategy", slug=available[0]["slug"]))
    return render_template("ira_strategies/index.html", portfolio=None, strategies=[])


@app.get("/ira/strategies")
def strategies():
    return render_template(
        "ira_strategies/manage.html", strategies=database.list_ira_strategies()
    )


@app.get("/ira/strategies/import")
def import_strategy():
    replace_id = request.values.get("replace", type=int)
    replacement = database.get_ira_strategy(replace_id) if replace_id else None
    if replace_id and replacement is None:
        abort(404)
    return render_template(
        "ira_strategies/import.html",
        replacement=replacement,
        drafts=[] if replacement else database.list_ira_strategy_import_batches(),
    )


@app.get("/ira/strategies/imports/<int:batch_id>")
def review_strategy_import(batch_id):
    batch = database.get_ira_strategy_import_batch(batch_id)
    if batch is None:
        abort(404)
    return render_template(
        "ira_strategies/review_import.html",
        batch=batch,
        submitted_scores=[],
    )


@app.get("/ira/analyzer/<slug>")
def strategy(slug):
    selected = database.get_ira_strategy_by_slug(slug)
    if selected is None:
        abort(404)
    return render_template(
        "ira_strategies/index.html",
        portfolio=selected,
        strategies=database.list_ira_strategies(),
    )


@app.get("/ira/strategies/<int:strategy_id>/edit")
def edit_strategy(strategy_id):
    selected = database.get_ira_strategy(strategy_id)
    if selected is None:
        abort(404)
    return render_template("ira_strategies/edit.html", portfolio=selected)


@app.get("/spending/analyzer")
def spending():
    requested_month = request.args.get("month", "").strip()
    month_start, next_month_start = services.month_bounds(
        requested_month or None, fallback=True
    )
    statement_posting_from = month_start.isoformat()
    statement_posting_to = next_month_start.isoformat()
    category_id = request.args.get("category", type=int)
    query = request.args.get("q", "").strip()
    card_name = request.args.get("card", "").strip()
    date_from = request.args.get("from", "").strip()
    date_to = request.args.get("to", "").strip()
    transactions = database.list_transactions(
        status="confirmed",
        category_id=category_id,
        include_excluded=False,
        query=query or None,
        card_name=card_name or None,
        date_from=date_from or None,
        date_to=date_to or None,
        statement_posting_from=statement_posting_from,
        statement_posting_to=statement_posting_to,
    )
    summaries = database.transaction_summary(
        statement_posting_from=statement_posting_from,
        statement_posting_to=statement_posting_to,
    )
    category_chart = [
        {
            "name": row["category"],
            "amount_cents": row["amount_cents"],
        }
        for row in summaries
        if row["amount_cents"] > 0
    ]
    return render_template(
        "spending/index.html",
        transactions=transactions,
        category_chart=category_chart,
        categories=database.list_categories(),
        card_names=database.list_card_names(),
        month_label=month_start.strftime("%B %Y"),
        filters={
            "month": month_start.strftime("%Y-%m"),
            "category": category_id,
            "q": query,
            "card": card_name,
            "from": date_from,
            "to": date_to,
        },
    )


@app.get("/spending/statements")
def import_statement_pdf():
    imports = database.list_imports()
    available_import_ids = {
        item["id"]
        for item in imports
        if services.statement_path(item["content_sha256"]).is_file()
    }
    return render_template(
        "spending/statements/import.html",
        imports=imports,
        available_import_ids=available_import_ids,
        tools={
            "pdftotext": shutil.which("pdftotext") is not None,
            "pdftoppm": shutil.which("pdftoppm") is not None,
            "tesseract": shutil.which("tesseract") is not None,
        },
    )


@app.get("/spending/statements/<int:import_id>")
def review_import(import_id):
    imported = database.get_import(import_id)
    if imported is None:
        abort(404)
    categories = database.list_categories()
    transactions = database.list_transactions(import_id=import_id)
    warnings = json.loads(imported["warnings"] or "[]")
    return render_template(
        "spending/statements/review.html",
        imported=imported,
        transactions=transactions,
        categories=categories,
        warnings=warnings,
        pdf_available=services.statement_path(imported["content_sha256"]).is_file(),
    )


@app.get("/spending/filters")
def merchant_filters():
    return render_template(
        "spending/filters.html",
        filters=database.list_filters(),
        categories=database.list_categories(),
    )


@app.errorhandler(RequestEntityTooLarge)
def upload_too_large(_error):
    if request.path.startswith("/api/"):
        return (
            jsonify(
                {
                    "error": {
                        "code": "payload_too_large",
                        "message": "The upload is larger than the request limit.",
                    }
                }
            ),
            413,
        )
    flash("The upload is larger than the request limit.", "error")
    return redirect(url_for("import_statement_pdf"))
