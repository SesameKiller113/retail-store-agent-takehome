from __future__ import annotations

from copy import deepcopy
from typing import Any


ITEM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "sku": {"type": "string", "description": "Exact SKU if known, such as HOOD-GRY-M."},
        "product_name": {"type": "string", "description": "Product name or natural product phrase."},
        "color": {"type": "string", "description": "Variant color if relevant, e.g. Blue, Black, Gray, Navy."},
        "size": {"type": "string", "description": "Variant size if relevant, e.g. S, M, L, Small, Medium, Large."},
        "quantity": {"type": "integer", "minimum": 1, "maximum": 100000},
    },
    "required": ["quantity"],
    "additionalProperties": False,
}

RETURN_ITEM_SCHEMA = deepcopy(ITEM_SCHEMA)
RETURN_ITEM_SCHEMA["properties"]["condition"] = {
    "type": "string",
    "enum": ["good", "damaged"],
    "description": "Condition for this specific returned item. Use this when items in the same return have mixed conditions.",
}


FUNCTIONS: list[dict[str, Any]] = [
    {
        "name": "ring_up_sale",
        "description": (
            "Create a sale, decrement sellable inventory, and price each unit using active promotions. "
            "Use customer_name only for known named customers; omit it for walk-ins."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "items": {"type": "array", "minItems": 1, "items": ITEM_SCHEMA},
                "customer_name": {"type": "string"},
                "payment_method": {"type": "string", "enum": ["cash", "card"]},
                "sale_date": {"type": "string", "description": "YYYY-MM-DD or today."},
                "order_discount_pct": {"type": "number", "minimum": 0, "maximum": 100},
            },
            "required": ["items"],
            "additionalProperties": False,
        },
    },
    {
        "name": "return_items",
        "description": (
            "Process a return against an original order. Refunds the actual price paid. "
            "Good items go back to sellable inventory; damaged items do not. If returned items have "
            "different conditions, set condition on each item."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "order_id": {"type": "string", "description": "Original order ID, e.g. O-1006."},
                "items": {"type": "array", "items": RETURN_ITEM_SCHEMA},
                "condition": {
                    "type": "string",
                    "enum": ["good", "damaged"],
                    "description": "Default condition for returned items that do not set their own condition.",
                },
                "return_date": {"type": "string", "description": "YYYY-MM-DD or today."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "create_promotion",
        "description": (
            "Create a percent-off promotion for a product or category over an inclusive date window. "
            "Use this for requests to create a sale, discount, promo, or '% off' event. "
            "Use product scope for phrases like 'hoodies' or 'Classic Tee'; use category scope for apparel or goods."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "percent_off": {"type": "number", "exclusiveMinimum": 0, "maximum": 100},
                "start_date": {"type": "string", "description": "YYYY-MM-DD."},
                "end_date": {"type": "string", "description": "YYYY-MM-DD."},
                "scope_type": {"type": "string", "enum": ["product", "category"]},
                "scope": {"type": "string", "description": "Product phrase, product_id, or category."},
                "description": {"type": "string"},
            },
            "required": ["percent_off", "start_date", "end_date", "scope_type", "scope"],
            "additionalProperties": False,
        },
    },
    {
        "name": "reorder_low_stock",
        "description": (
            "Create purchase orders for every SKU at or below its reorder point, selecting the lowest-cost "
            "supplier with lead_time_days <= 10."
        ),
        "parameters": {
            "type": "object",
            "properties": {"order_date": {"type": "string", "description": "YYYY-MM-DD or today."}},
            "additionalProperties": False,
        },
    },
    {
        "name": "receive_purchase_order",
        "description": (
            "Receive all or part of an open purchase order. If the user states an open PO exists but no "
            "matching PO is in session memory, record it first, then receive against it."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "supplier_name": {"type": "string"},
                "product_name": {"type": "string"},
                "ordered_qty": {"type": "integer", "minimum": 1},
                "received_qty": {"type": "integer", "minimum": 1},
                "received_date": {"type": "string", "description": "YYYY-MM-DD or today."},
                "sku": {"type": "string"},
                "color": {"type": "string"},
                "size": {"type": "string"},
            },
            "required": ["supplier_name", "product_name", "ordered_qty", "received_qty"],
            "additionalProperties": False,
        },
    },
    {
        "name": "top_products_by_margin",
        "description": (
            "Report products ranked by dollar margin. Use this for top margin, profit margin, "
            "most profitable products, and profitability questions. 'Last month' means May 2026."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "period": {"type": "string", "description": "Use last_month for May 2026."},
                "start_date": {"type": "string"},
                "end_date": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "stockout_risk_report",
        "description": (
            "Report products about to stock out or inventory at risk of stocking out. Uses May sales "
            "velocity and flags products at/below reorder point or with fewer than 14 days of cover."
        ),
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    },
]


def openai_tools() -> list[dict[str, Any]]:
    tools = []
    for function in FUNCTIONS:
        function_def = deepcopy(function)
        tools.append({"type": "function", "function": function_def})
    return tools
