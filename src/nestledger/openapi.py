"""OpenAPI description for the NestLedger agent API."""

from __future__ import annotations


def _json_body(schema, required=False):
    return {
        "required": required,
        "content": {"application/json": {"schema": schema}},
    }


def _upload_body(description):
    return {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "properties": {
                        "file": {"type": "string", "format": "binary"},
                        "files": {
                            "type": "array",
                            "items": {"type": "string", "format": "binary"},
                        },
                    },
                },
                "description": description,
            }
        },
    }


def _ok(description="Success"):
    return {"description": description}


def _ref(name):
    return {"$ref": f"#/components/schemas/{name}"}


def _response(schema_name, description="Success"):
    return {
        "description": description,
        "content": {"application/json": {"schema": _ref(schema_name)}},
    }


TRANSACTION_FIELDS = {
    "id": {"type": "integer"},
    "import_id": {"type": "integer"},
    "source_row": {"type": "integer"},
    "transaction_date": {"type": "string", "format": "date", "nullable": True},
    "original_description": {"type": "string"},
    "merchant": {"type": "string"},
    "normalized_merchant": {"type": "string"},
    "amount_cents": {"type": "integer"},
    "category_id": {"type": "integer", "nullable": True},
    "category_name": {"type": "string", "nullable": True},
    "excluded": {"type": "boolean"},
    "needs_review": {"type": "boolean"},
}

ERROR_STATUS = {
    "400": "Malformed JSON",
    "401": "Missing or invalid bearer token",
    "404": "Resource not found",
    "409": "Conflict",
    "413": "Upload too large",
    "415": "Unsupported media type",
    "422": "Validation failed",
}


def _standard_errors(*exclude):
    return {
        status: {
            "description": description,
            "content": {"application/json": {"schema": _ref("Error")}},
        }
        for status, description in ERROR_STATUS.items()
        if status not in exclude
    }


OPENAPI = {
    "openapi": "3.1.0",
    "info": {
        "title": "NestLedger Agent API",
        "version": "1.0.0",
        "description": (
            "JSON API for uploading statements, reviewing and categorizing "
            "transactions, managing filters and categories, reading spending "
            "summaries, and managing IRA strategies. Send "
            "`Authorization: Bearer <NESTLEDGER_API_TOKEN>` when a token is "
            "configured; if no token is configured the API is unauthenticated."
        ),
    },
    "servers": [{"url": "/api"}],
    "security": [{"bearerAuth": []}, {}],
    "components": {
        "securitySchemes": {
            "bearerAuth": {
                "type": "http",
                "scheme": "bearer",
                "description": (
                    "Required only when NESTLEDGER_API_TOKEN is configured."
                ),
            }
        },
        "schemas": {
            "Error": {
                "type": "object",
                "properties": {
                    "error": {
                        "type": "object",
                        "properties": {
                            "code": {"type": "string"},
                            "message": {"type": "string"},
                            "details": {"nullable": True},
                        },
                        "required": ["code", "message"],
                    }
                },
                "required": ["error"],
            },
            "Meta": {
                "type": "object",
                "properties": {
                    "count": {"type": "integer"},
                    "limit": {"type": "integer"},
                    "offset": {"type": "integer"},
                    "total": {"type": "integer"},
                },
            },
            "Transaction": {
                "type": "object",
                "properties": TRANSACTION_FIELDS,
            },
            "Import": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "filename": {"type": "string"},
                    "content_sha256": {"type": "string"},
                    "card_name": {"type": "string", "nullable": True},
                    "issuer": {"type": "string", "nullable": True},
                    "statement_start": {"type": "string", "nullable": True},
                    "statement_end": {"type": "string", "nullable": True},
                    "statement_posting_date": {"type": "string", "nullable": True},
                    "status": {"type": "string", "enum": ["draft", "confirmed"]},
                    "extraction_method": {"type": "string", "nullable": True},
                    "warnings": {"type": "array", "items": {"type": "string"}},
                    "transaction_count": {"type": "integer"},
                    "created_at": {"type": "string"},
                    "updated_at": {"type": "string"},
                    "confirmed_at": {"type": "string", "nullable": True},
                    "transactions": {"type": "array", "items": _ref("Transaction")},
                },
            },
            "Category": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "name": {"type": "string"},
                },
            },
            "Filter": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "pattern": {"type": "string"},
                    "match_type": {"type": "string", "enum": ["exact", "contains"]},
                    "category_id": {"type": "integer", "nullable": True},
                    "category_name": {"type": "string", "nullable": True},
                    "excluded": {"type": "boolean"},
                },
            },
            "Holding": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "category": {"type": "string"},
                    "asset": {"type": "string"},
                    "ticker": {"type": "string"},
                    "allocation_bps": {"type": "integer"},
                    "allocation": {"type": "number"},
                },
            },
            "StrategyInput": {
                "type": "object",
                "required": ["name", "risk_score"],
                "properties": {
                    "name": {"type": "string"},
                    "risk_score": {"type": "integer", "minimum": 1, "maximum": 10},
                    "categories": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["name", "holdings"],
                            "properties": {
                                "name": {"type": "string"},
                                "holdings": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "required": ["asset", "allocation_bps"],
                                        "properties": {
                                            "asset": {"type": "string"},
                                            "ticker": {"type": "string"},
                                            "allocation_bps": {"type": "integer"},
                                        },
                                    },
                                },
                            },
                        },
                    },
                    "holdings": {
                        "type": "array",
                        "description": "Flattened alternative to categories.",
                        "items": {
                            "type": "object",
                            "required": ["category", "asset", "allocation_bps"],
                            "properties": {
                                "category": {"type": "string"},
                                "asset": {"type": "string"},
                                "ticker": {"type": "string"},
                                "allocation_bps": {"type": "integer"},
                            },
                        },
                    },
                },
            },
            "Strategy": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "name": {"type": "string"},
                    "slug": {"type": "string"},
                    "risk_score": {"type": "integer"},
                    "source_filename": {"type": "string", "nullable": True},
                    "categories": {"type": "array", "items": {"type": "object"}},
                    "holdings": {"type": "array", "items": _ref("Holding")},
                },
            },
        },
    },
    "paths": {
        "/health": {
            "get": {
                "tags": ["Meta"],
                "summary": "Health check (no authentication)",
                "security": [],
                "responses": {
                    "200": {
                        "description": "Service is running",
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "status": {"type": "string"},
                                        "version": {"type": "string"},
                                    },
                                }
                            }
                        },
                    }
                },
            }
        },
        "/": {
            "get": {
                "tags": ["Meta"],
                "summary": "API index",
                "responses": {"200": _ok(), **_standard_errors("404")},
            }
        },
        "/openapi.json": {
            "get": {
                "tags": ["Meta"],
                "summary": "OpenAPI document",
                "responses": {"200": _ok()},
            }
        },
        "/context": {
            "get": {
                "tags": ["Meta"],
                "summary": "Categories, cards, months and current month",
                "responses": {"200": _ok(), **_standard_errors()},
            }
        },
        "/statements": {
            "post": {
                "tags": ["Statements"],
                "summary": "Upload one or more PDF statements",
                "requestBody": _upload_body(
                    "Use `file` for one PDF or `files` for a batch."
                ),
                "responses": {
                    "200": _response("Import", "Duplicate statement"),
                    "201": _response("Import", "Statement parsed into a draft"),
                    "207": _ok("Batch results"),
                    **_standard_errors("404", "409"),
                },
            }
        },
        "/imports": {
            "get": {
                "tags": ["Statements"],
                "summary": "List statement imports",
                "parameters": [
                    {
                        "name": "status",
                        "in": "query",
                        "schema": {"type": "string", "enum": ["draft", "confirmed"]},
                    },
                    {"name": "limit", "in": "query", "schema": {"type": "integer"}},
                    {"name": "offset", "in": "query", "schema": {"type": "integer"}},
                ],
                "responses": {"200": _ok(), **_standard_errors()},
            }
        },
        "/imports/{import_id}": {
            "get": {
                "tags": ["Statements"],
                "summary": "Get an import with its transactions",
                "parameters": [
                    {
                        "name": "import_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "integer"},
                    }
                ],
                "responses": {"200": _response("Import"), **_standard_errors()},
            },
            "patch": {
                "tags": ["Statements"],
                "summary": "Update an import's card name (save draft without confirming)",
                "parameters": [
                    {
                        "name": "import_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "integer"},
                    }
                ],
                "requestBody": _json_body(
                    {
                        "type": "object",
                        "required": ["card_name"],
                        "properties": {"card_name": {"type": "string"}},
                    },
                    required=True,
                ),
                "responses": {"200": _response("Import"), **_standard_errors()},
            },
            "delete": {
                "tags": ["Statements"],
                "summary": "Delete an import and its archived PDF",
                "parameters": [
                    {
                        "name": "import_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "integer"},
                    }
                ],
                "responses": {"204": _ok("Deleted"), **_standard_errors()},
            },
        },
        "/imports/{import_id}/transactions": {
            "get": {
                "tags": ["Statements"],
                "summary": "List an import's transactions",
                "parameters": [
                    {
                        "name": "import_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "integer"},
                    },
                    {"name": "limit", "in": "query", "schema": {"type": "integer"}},
                    {"name": "offset", "in": "query", "schema": {"type": "integer"}},
                ],
                "responses": {"200": _ok(), **_standard_errors()},
            }
        },
        "/imports/{import_id}/confirm": {
            "post": {
                "tags": ["Statements"],
                "summary": "Confirm a draft import",
                "parameters": [
                    {
                        "name": "import_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "integer"},
                    }
                ],
                "requestBody": _json_body(
                    {
                        "type": "object",
                        "properties": {"card_name": {"type": "string"}},
                    }
                ),
                "responses": {"200": _response("Import"), **_standard_errors()},
            }
        },
        "/imports/{import_id}/pdf": {
            "get": {
                "tags": ["Statements"],
                "summary": "Download the original PDF",
                "parameters": [
                    {
                        "name": "import_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "integer"},
                    }
                ],
                "responses": {
                    "200": {"description": "PDF", "content": {"application/pdf": {}}},
                    **_standard_errors(),
                },
            }
        },
        "/transactions": {
            "get": {
                "tags": ["Transactions"],
                "summary": "Search transactions",
                "parameters": [
                    {"name": "import_id", "in": "query", "schema": {"type": "integer"}},
                    {
                        "name": "status",
                        "in": "query",
                        "schema": {"type": "string", "enum": ["draft", "confirmed"]},
                    },
                    {
                        "name": "category_id",
                        "in": "query",
                        "schema": {"type": "integer"},
                    },
                    {"name": "card", "in": "query", "schema": {"type": "string"}},
                    {"name": "q", "in": "query", "schema": {"type": "string"}},
                    {
                        "name": "from",
                        "in": "query",
                        "schema": {"type": "string", "format": "date"},
                    },
                    {
                        "name": "to",
                        "in": "query",
                        "schema": {"type": "string", "format": "date"},
                    },
                    {
                        "name": "month",
                        "in": "query",
                        "schema": {"type": "string", "example": "2026-11"},
                    },
                    {
                        "name": "include_excluded",
                        "in": "query",
                        "schema": {"type": "boolean"},
                    },
                    {"name": "limit", "in": "query", "schema": {"type": "integer"}},
                    {"name": "offset", "in": "query", "schema": {"type": "integer"}},
                ],
                "responses": {"200": _ok(), **_standard_errors()},
            }
        },
        "/transactions/{transaction_id}": {
            "get": {
                "tags": ["Transactions"],
                "summary": "Get one transaction",
                "parameters": [
                    {
                        "name": "transaction_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "integer"},
                    }
                ],
                "responses": {"200": _response("Transaction"), **_standard_errors()},
            },
            "patch": {
                "tags": ["Transactions"],
                "summary": "Update a transaction's category, merchant, amount, date or exclusion",
                "parameters": [
                    {
                        "name": "transaction_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "integer"},
                    }
                ],
                "requestBody": _json_body(
                    {
                        "type": "object",
                        "properties": {
                            "category_id": {"type": "integer", "nullable": True},
                            "category": {
                                "type": "string",
                                "description": "Category name alternative to category_id",
                            },
                            "merchant": {"type": "string"},
                            "amount_cents": {"type": "integer"},
                            "transaction_date": {"type": "string", "format": "date"},
                            "excluded": {"type": "boolean"},
                            "needs_review": {"type": "boolean"},
                            "save_rule": {
                                "type": "boolean",
                                "description": "Remember an exact merchant rule",
                            },
                        },
                    }
                ),
                "responses": {"200": _response("Transaction"), **_standard_errors()},
            },
        },
        "/transactions/bulk-categorize": {
            "post": {
                "tags": ["Transactions"],
                "summary": "Categorize several transactions atomically",
                "requestBody": _json_body(
                    {
                        "type": "object",
                        "required": ["assignments"],
                        "properties": {
                            "assignments": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "required": ["transaction_id"],
                                    "properties": {
                                        "transaction_id": {"type": "integer"},
                                        "category_id": {"type": "integer"},
                                        "category": {"type": "string"},
                                        "excluded": {"type": "boolean"},
                                    },
                                },
                            },
                            "save_rule": {"type": "boolean"},
                        },
                    },
                    required=True,
                ),
                "responses": {"200": _ok(), **_standard_errors()},
            }
        },
        "/categories": {
            "get": {
                "tags": ["Categories"],
                "summary": "List categories",
                "responses": {"200": _ok(), **_standard_errors()},
            },
            "post": {
                "tags": ["Categories"],
                "summary": "Create a category",
                "requestBody": _json_body(
                    {
                        "type": "object",
                        "required": ["name"],
                        "properties": {"name": {"type": "string"}},
                    },
                    required=True,
                ),
                "responses": {"201": _response("Category"), **_standard_errors()},
            },
        },
        "/categories/{category_id}": {
            "get": {
                "tags": ["Categories"],
                "summary": "Get a category",
                "parameters": [
                    {
                        "name": "category_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "integer"},
                    }
                ],
                "responses": {"200": _response("Category"), **_standard_errors()},
            },
            "patch": {
                "tags": ["Categories"],
                "summary": "Rename a category",
                "parameters": [
                    {
                        "name": "category_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "integer"},
                    }
                ],
                "requestBody": _json_body(
                    {
                        "type": "object",
                        "required": ["name"],
                        "properties": {"name": {"type": "string"}},
                    },
                    required=True,
                ),
                "responses": {"200": _response("Category"), **_standard_errors()},
            },
            "delete": {
                "tags": ["Categories"],
                "summary": "Delete a category",
                "parameters": [
                    {
                        "name": "category_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "integer"},
                    }
                ],
                "responses": {"204": _ok("Deleted"), **_standard_errors()},
            },
        },
        "/filters": {
            "get": {
                "tags": ["Filters"],
                "summary": "List merchant filters",
                "responses": {"200": _ok(), **_standard_errors()},
            },
            "post": {
                "tags": ["Filters"],
                "summary": "Create or update a filter and apply it to existing transactions",
                "requestBody": _json_body(
                    {
                        "type": "object",
                        "required": ["pattern"],
                        "properties": {
                            "pattern": {"type": "string"},
                            "match_type": {
                                "type": "string",
                                "enum": ["exact", "contains"],
                            },
                            "category_id": {"type": "integer", "nullable": True},
                            "excluded": {"type": "boolean"},
                        },
                    },
                    required=True,
                ),
                "responses": {"201": _ok(), **_standard_errors()},
            },
        },
        "/filters/{filter_id}": {
            "patch": {
                "tags": ["Filters"],
                "summary": "Update a filter",
                "parameters": [
                    {
                        "name": "filter_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "integer"},
                    }
                ],
                "requestBody": _json_body(
                    {
                        "type": "object",
                        "properties": {
                            "pattern": {"type": "string"},
                            "match_type": {
                                "type": "string",
                                "enum": ["exact", "contains"],
                            },
                            "category_id": {"type": "integer", "nullable": True},
                            "excluded": {"type": "boolean"},
                            "apply": {"type": "boolean"},
                        },
                    }
                ),
                "responses": {"200": _ok(), **_standard_errors()},
            },
            "delete": {
                "tags": ["Filters"],
                "summary": "Delete a filter",
                "parameters": [
                    {
                        "name": "filter_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "integer"},
                    }
                ],
                "responses": {"204": _ok("Deleted"), **_standard_errors()},
            },
        },
        "/spending/summary": {
            "get": {
                "tags": ["Spending"],
                "summary": "Category totals for a statement month",
                "parameters": [
                    {
                        "name": "month",
                        "in": "query",
                        "schema": {"type": "string", "example": "2026-11"},
                    },
                    {"name": "card", "in": "query", "schema": {"type": "string"}},
                    {
                        "name": "category_id",
                        "in": "query",
                        "schema": {"type": "integer"},
                    },
                    {"name": "import_id", "in": "query", "schema": {"type": "integer"}},
                    {
                        "name": "from",
                        "in": "query",
                        "schema": {"type": "string", "format": "date"},
                    },
                    {
                        "name": "to",
                        "in": "query",
                        "schema": {"type": "string", "format": "date"},
                    },
                    {
                        "name": "include_excluded",
                        "in": "query",
                        "schema": {"type": "boolean"},
                    },
                ],
                "responses": {"200": _ok(), **_standard_errors()},
            }
        },
        "/strategies": {
            "get": {
                "tags": ["Strategies"],
                "summary": "List IRA strategies",
                "responses": {"200": _ok(), **_standard_errors()},
            },
            "post": {
                "tags": ["Strategies"],
                "summary": "Create an IRA strategy",
                "requestBody": _json_body(_ref("StrategyInput"), required=True),
                "responses": {"201": _response("Strategy"), **_standard_errors()},
            },
        },
        "/strategies/{ref}": {
            "get": {
                "tags": ["Strategies"],
                "summary": "Get a strategy by id or slug",
                "parameters": [
                    {
                        "name": "ref",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "string"},
                    }
                ],
                "responses": {"200": _response("Strategy"), **_standard_errors()},
            },
            "put": {
                "tags": ["Strategies"],
                "summary": "Replace a strategy's holdings",
                "parameters": [
                    {
                        "name": "ref",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "string"},
                    }
                ],
                "requestBody": _json_body(_ref("StrategyInput"), required=True),
                "responses": {"200": _response("Strategy"), **_standard_errors()},
            },
            "delete": {
                "tags": ["Strategies"],
                "summary": "Delete a strategy",
                "parameters": [
                    {
                        "name": "ref",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "string"},
                    }
                ],
                "responses": {"204": _ok("Deleted"), **_standard_errors()},
            },
        },
        "/strategies/import": {
            "post": {
                "tags": ["Strategies"],
                "summary": "Upload strategy CSV files into a draft batch",
                "parameters": [
                    {
                        "name": "replace",
                        "in": "query",
                        "schema": {"type": "integer"},
                        "description": "Existing strategy id to replace",
                    }
                ],
                "requestBody": {
                    "required": True,
                    "content": {
                        "multipart/form-data": {
                            "schema": {
                                "type": "object",
                                "properties": {
                                    "file": {"type": "string", "format": "binary"},
                                    "files": {
                                        "type": "array",
                                        "items": {"type": "string", "format": "binary"},
                                    },
                                },
                            }
                        }
                    },
                },
                "responses": {"201": _ok(), **_standard_errors()},
            }
        },
        "/strategies/imports": {
            "get": {
                "tags": ["Strategies"],
                "summary": "List strategy import drafts",
                "responses": {"200": _ok(), **_standard_errors()},
            }
        },
        "/strategies/imports/{batch_id}": {
            "get": {
                "tags": ["Strategies"],
                "summary": "Get a strategy import draft",
                "parameters": [
                    {
                        "name": "batch_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "integer"},
                    }
                ],
                "responses": {"200": _ok(), **_standard_errors()},
            },
            "delete": {
                "tags": ["Strategies"],
                "summary": "Delete a strategy import draft",
                "parameters": [
                    {
                        "name": "batch_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "integer"},
                    }
                ],
                "responses": {"204": _ok("Deleted"), **_standard_errors()},
            },
        },
        "/strategies/imports/{batch_id}/confirm": {
            "post": {
                "tags": ["Strategies"],
                "summary": "Confirm a strategy import draft",
                "parameters": [
                    {
                        "name": "batch_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "integer"},
                    }
                ],
                "requestBody": _json_body(
                    {
                        "type": "object",
                        "required": ["risk_scores"],
                        "properties": {
                            "risk_scores": {
                                "type": "array",
                                "items": {
                                    "type": "integer",
                                    "minimum": 1,
                                    "maximum": 10,
                                },
                            }
                        },
                    },
                    required=True,
                ),
                "responses": {"200": _ok(), **_standard_errors()},
            }
        },
    },
}
