from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any


TODAY = date(2026, 6, 19)
LAST_MONTH_START = date(2026, 5, 1)
LAST_MONTH_END = date(2026, 5, 31)


@dataclass(frozen=True)
class ProductVariant:
    sku: str
    product_id: str
    product_name: str
    category: str
    color: str | None
    size: str | None
    retail_price: Decimal

    @property
    def display_name(self) -> str:
        parts = [self.product_name]
        if self.color:
            parts.append(self.color)
        if self.size:
            parts.append(self.size)
        return " ".join(parts)


@dataclass(frozen=True)
class Customer:
    customer_id: str
    name: str
    email: str
    joined_date: date


@dataclass(frozen=True)
class Supplier:
    supplier_id: str
    supplier_name: str


@dataclass(frozen=True)
class SupplierOffer:
    supplier_id: str
    product_id: str
    unit_cost: Decimal
    lead_time_days: int


@dataclass
class InventoryItem:
    sku: str
    on_hand_qty: int
    reorder_point: int
    reorder_qty: int


@dataclass
class Order:
    order_id: str
    order_date: date
    customer_id: str | None
    order_discount_pct: Decimal
    payment_method: str


@dataclass
class OrderLine:
    order_id: str
    line_no: int
    sku: str
    quantity: int
    unit_price: Decimal


@dataclass
class ReturnRecord:
    return_id: str
    return_date: date
    order_id: str
    sku: str
    quantity: int
    condition: str
    refund_amount: Decimal


@dataclass
class Promotion:
    promo_id: str
    description: str
    type: str
    value: Decimal
    scope_type: str
    scope_ref: str
    start_date: date
    end_date: date


@dataclass
class PurchaseOrderLine:
    sku: str
    product_id: str
    quantity_ordered: int
    quantity_received: int
    unit_cost: Decimal
    lead_time_days: int

    @property
    def quantity_open(self) -> int:
        return self.quantity_ordered - self.quantity_received


@dataclass
class PurchaseOrder:
    po_id: str
    supplier_id: str
    order_date: date
    status: str
    lines: list[PurchaseOrderLine] = field(default_factory=list)


@dataclass
class SessionMemory:
    last_order_id: str | None = None
    last_return_id: str | None = None
    last_purchase_order_id: str | None = None
    conversation: list[dict[str, str]] = field(default_factory=list)

    def remember_turn(self, user_message: str, assistant_message: str) -> None:
        self.conversation.append({"role": "user", "content": user_message})
        self.conversation.append({"role": "assistant", "content": assistant_message})
        self.conversation = self.conversation[-12:]


@dataclass(frozen=True)
class Action:
    name: str
    args: dict[str, Any]


@dataclass
class ToolResult:
    ok: bool
    message: str
    data: dict[str, Any] = field(default_factory=dict)
