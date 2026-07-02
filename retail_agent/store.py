from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Iterable

from .errors import AmbiguousMatchError, NotFoundError, ValidationError
from .models import (
    Customer,
    InventoryItem,
    Order,
    OrderLine,
    ProductVariant,
    Promotion,
    PurchaseOrder,
    PurchaseOrderLine,
    ReturnRecord,
    SessionMemory,
    Supplier,
    SupplierOffer,
    TODAY,
)
from .money import to_decimal
from .utils import next_id, normalize_text


SIZE_ALIASES = {
    "s": "S",
    "small": "S",
    "m": "M",
    "medium": "M",
    "med": "M",
    "l": "L",
    "large": "L",
}

COLOR_ALIASES = {
    "blue": "Blue",
    "black": "Black",
    "gray": "Gray",
    "grey": "Gray",
    "navy": "Navy",
}

PRODUCT_ALIASES = {
    "classic tee": "P-TEE",
    "classic tees": "P-TEE",
    "tee": "P-TEE",
    "tees": "P-TEE",
    "t shirt": "P-TEE",
    "t shirts": "P-TEE",
    "shirt": "P-TEE",
    "shirts": "P-TEE",
    "hoodie": "P-HOOD",
    "hoodies": "P-HOOD",
    "pullover hoodie": "P-HOOD",
    "pullover hoodies": "P-HOOD",
    "canvas tote": "P-TOTE",
    "canvas totes": "P-TOTE",
    "tote": "P-TOTE",
    "totes": "P-TOTE",
    "ceramic mug": "P-MUG",
    "ceramic mugs": "P-MUG",
    "mug": "P-MUG",
    "mugs": "P-MUG",
    "wool sock": "P-SOCK",
    "wool socks": "P-SOCK",
    "sock": "P-SOCK",
    "socks": "P-SOCK",
}


def _read_csv(data_dir: Path, filename: str) -> list[dict[str, str]]:
    path = data_dir / filename
    if not path.is_file():
        raise FileNotFoundError(f"Required data file is missing: {path}")
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _parse_optional(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


@dataclass
class RetailStore:
    products: dict[str, ProductVariant]
    customers: dict[str, Customer]
    suppliers: dict[str, Supplier]
    supplier_offers: list[SupplierOffer]
    inventory: dict[str, InventoryItem]
    orders: dict[str, Order]
    order_lines: list[OrderLine]
    returns: list[ReturnRecord]
    promotions: list[Promotion]
    purchase_orders: dict[str, PurchaseOrder]
    today: date = TODAY
    session: SessionMemory = field(default_factory=SessionMemory)

    @classmethod
    def load(cls, data_dir: str | Path) -> "RetailStore":
        root = Path(data_dir).resolve()
        products = {
            row["sku"]: ProductVariant(
                sku=row["sku"],
                product_id=row["product_id"],
                product_name=row["product_name"],
                category=row["category"],
                color=_parse_optional(row.get("color")),
                size=_parse_optional(row.get("size")),
                retail_price=to_decimal(row["retail_price"]),
            )
            for row in _read_csv(root, "products.csv")
        }
        customers = {
            row["customer_id"]: Customer(
                customer_id=row["customer_id"],
                name=row["name"],
                email=row["email"],
                joined_date=date.fromisoformat(row["joined_date"]),
            )
            for row in _read_csv(root, "customers.csv")
        }
        suppliers = {
            row["supplier_id"]: Supplier(
                supplier_id=row["supplier_id"],
                supplier_name=row["supplier_name"],
            )
            for row in _read_csv(root, "suppliers.csv")
        }
        offers = [
            SupplierOffer(
                supplier_id=row["supplier_id"],
                product_id=row["product_id"],
                unit_cost=to_decimal(row["unit_cost"]),
                lead_time_days=int(row["lead_time_days"]),
            )
            for row in _read_csv(root, "supplier_catalog.csv")
        ]
        inventory = {
            row["sku"]: InventoryItem(
                sku=row["sku"],
                on_hand_qty=int(row["on_hand_qty"]),
                reorder_point=int(row["reorder_point"]),
                reorder_qty=int(row["reorder_qty"]),
            )
            for row in _read_csv(root, "inventory.csv")
        }
        orders = {
            row["order_id"]: Order(
                order_id=row["order_id"],
                order_date=date.fromisoformat(row["order_date"]),
                customer_id=_parse_optional(row.get("customer_id")),
                order_discount_pct=to_decimal(row["order_discount_pct"]),
                payment_method=row["payment_method"],
            )
            for row in _read_csv(root, "orders.csv")
        }
        order_lines = [
            OrderLine(
                order_id=row["order_id"],
                line_no=int(row["line_no"]),
                sku=row["sku"],
                quantity=int(row["quantity"]),
                unit_price=to_decimal(row["unit_price"]),
            )
            for row in _read_csv(root, "order_lines.csv")
        ]
        returns = [
            ReturnRecord(
                return_id=row["return_id"],
                return_date=date.fromisoformat(row["return_date"]),
                order_id=row["order_id"],
                sku=row["sku"],
                quantity=int(row["quantity"]),
                condition=row["condition"],
                refund_amount=to_decimal(row["refund_amount"]),
            )
            for row in _read_csv(root, "returns.csv")
        ]
        promotions = [
            Promotion(
                promo_id=row["promo_id"],
                description=row["description"],
                type=row["type"],
                value=to_decimal(row["value"]),
                scope_type=row["scope_type"],
                scope_ref=row["scope_ref"],
                start_date=date.fromisoformat(row["start_date"]),
                end_date=date.fromisoformat(row["end_date"]),
            )
            for row in _read_csv(root, "promotions.csv")
        ]
        cls._validate_referential_integrity(
            products=products,
            customers=customers,
            suppliers=suppliers,
            offers=offers,
            inventory=inventory,
            orders=orders,
            order_lines=order_lines,
            returns=returns,
        )
        return cls(
            products=products,
            customers=customers,
            suppliers=suppliers,
            supplier_offers=offers,
            inventory=inventory,
            orders=orders,
            order_lines=order_lines,
            returns=returns,
            promotions=promotions,
            purchase_orders={},
        )

    @staticmethod
    def _validate_referential_integrity(
        *,
        products: dict[str, ProductVariant],
        customers: dict[str, Customer],
        suppliers: dict[str, Supplier],
        offers: Iterable[SupplierOffer],
        inventory: dict[str, InventoryItem],
        orders: dict[str, Order],
        order_lines: list[OrderLine],
        returns: list[ReturnRecord],
    ) -> None:
        product_ids = {product.product_id for product in products.values()}
        for sku in inventory:
            if sku not in products:
                raise ValidationError(f"Inventory references unknown SKU {sku}.")
        for offer in offers:
            if offer.supplier_id not in suppliers:
                raise ValidationError(f"Supplier catalog references unknown supplier {offer.supplier_id}.")
            if offer.product_id not in product_ids:
                raise ValidationError(f"Supplier catalog references unknown product {offer.product_id}.")
        for order in orders.values():
            if order.customer_id and order.customer_id not in customers:
                raise ValidationError(f"Order {order.order_id} references unknown customer {order.customer_id}.")
        for line in order_lines:
            if line.order_id not in orders:
                raise ValidationError(f"Order line references unknown order {line.order_id}.")
            if line.sku not in products:
                raise ValidationError(f"Order line references unknown SKU {line.sku}.")
        for return_record in returns:
            if return_record.order_id not in orders:
                raise ValidationError(f"Return references unknown order {return_record.order_id}.")
            if return_record.sku not in products:
                raise ValidationError(f"Return references unknown SKU {return_record.sku}.")

    def product_ids(self) -> set[str]:
        return {product.product_id for product in self.products.values()}

    def product_name_for_id(self, product_id: str) -> str:
        for product in self.products.values():
            if product.product_id == product_id:
                return product.product_name
        return product_id

    def variants_for_product(self, product_id: str) -> list[ProductVariant]:
        return [product for product in self.products.values() if product.product_id == product_id]

    def resolve_product_id(self, query: str) -> str:
        normalized = normalize_text(query)
        if not normalized:
            raise NotFoundError("Missing product name.")
        if query in self.product_ids():
            return query
        for product_id in self.product_ids():
            if normalize_text(self.product_name_for_id(product_id)) == normalized:
                return product_id
        if normalized in PRODUCT_ALIASES:
            return PRODUCT_ALIASES[normalized]
        for alias, product_id in PRODUCT_ALIASES.items():
            if alias in normalized:
                return product_id
        matches = [
            product_id
            for product_id in self.product_ids()
            if normalized in normalize_text(self.product_name_for_id(product_id))
        ]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            names = ", ".join(self.product_name_for_id(product_id) for product_id in matches)
            raise AmbiguousMatchError(f"Product '{query}' is ambiguous. Did you mean {names}?")
        raise NotFoundError(f"I could not find a product matching '{query}'.")

    def resolve_sku(
        self,
        *,
        sku: str | None = None,
        product_query: str | None = None,
        color: str | None = None,
        size: str | None = None,
    ) -> str:
        if sku:
            normalized_sku = sku.strip().upper()
            if normalized_sku not in self.products:
                raise NotFoundError(f"I could not find SKU {sku}.")
            return normalized_sku
        product_id = self.resolve_product_id(product_query or "")
        candidates = self.variants_for_product(product_id)
        color_value = self.normalize_color(color)
        size_value = self.normalize_size(size)
        if color_value:
            candidates = [product for product in candidates if product.color == color_value]
        if size_value:
            candidates = [product for product in candidates if product.size == size_value]
        if len(candidates) == 1:
            return candidates[0].sku
        if not candidates:
            requested = " ".join(part for part in [color_value, size_value, product_query] if part)
            raise NotFoundError(f"I could not find a sellable SKU for '{requested}'.")
        choices = ", ".join(product.display_name for product in candidates)
        raise AmbiguousMatchError(f"Please specify the variant. Matching options: {choices}.")

    def normalize_color(self, color: str | None) -> str | None:
        normalized = normalize_text(color)
        if not normalized:
            return None
        if normalized in COLOR_ALIASES:
            return COLOR_ALIASES[normalized]
        valid = sorted({product.color for product in self.products.values() if product.color})
        raise NotFoundError(f"Unknown color '{color}'. Valid colors are: {', '.join(valid)}.")

    def normalize_size(self, size: str | None) -> str | None:
        normalized = normalize_text(size)
        if not normalized:
            return None
        if normalized in SIZE_ALIASES:
            return SIZE_ALIASES[normalized]
        valid = sorted({product.size for product in self.products.values() if product.size})
        raise NotFoundError(f"Unknown size '{size}'. Valid sizes are: {', '.join(valid)}.")

    def resolve_customer_id(self, customer_name: str | None) -> str | None:
        if not customer_name:
            return None
        normalized = normalize_text(customer_name)
        if normalized in {"walk in", "walkin", "walk in customer"}:
            return None
        matches = [
            customer
            for customer in self.customers.values()
            if normalized == normalize_text(customer.name) or normalized in normalize_text(customer.name)
        ]
        if len(matches) == 1:
            return matches[0].customer_id
        if len(matches) > 1:
            names = ", ".join(customer.name for customer in matches)
            raise AmbiguousMatchError(f"Customer '{customer_name}' is ambiguous. Did you mean {names}?")
        raise NotFoundError(f"I could not find customer '{customer_name}'.")

    def resolve_supplier_id(self, supplier_name: str) -> str:
        normalized = normalize_text(supplier_name)
        matches = [
            supplier
            for supplier in self.suppliers.values()
            if normalized == normalize_text(supplier.supplier_name)
            or normalized in normalize_text(supplier.supplier_name)
        ]
        if len(matches) == 1:
            return matches[0].supplier_id
        if len(matches) > 1:
            names = ", ".join(supplier.supplier_name for supplier in matches)
            raise AmbiguousMatchError(f"Supplier '{supplier_name}' is ambiguous. Did you mean {names}?")
        raise NotFoundError(f"I could not find supplier '{supplier_name}'.")

    def northwind_cost(self, product_id: str) -> Decimal:
        northwind = self.resolve_supplier_id("Northwind")
        for offer in self.supplier_offers:
            if offer.supplier_id == northwind and offer.product_id == product_id:
                return offer.unit_cost
        raise ValidationError(f"Northwind cost is missing for product {product_id}.")

    def best_restock_offer(self, product_id: str) -> SupplierOffer:
        eligible = [
            offer
            for offer in self.supplier_offers
            if offer.product_id == product_id and offer.lead_time_days <= 10
        ]
        if not eligible:
            raise NotFoundError(f"No eligible supplier can deliver {product_id} within 10 days.")
        return sorted(eligible, key=lambda offer: (offer.unit_cost, offer.lead_time_days, offer.supplier_id))[0]

    def next_order_id(self) -> str:
        return next_id(list(self.orders), "O-")

    def next_return_id(self) -> str:
        return next_id([record.return_id for record in self.returns], "R-", start=2000)

    def next_promo_id(self) -> str:
        return next_id([promo.promo_id for promo in self.promotions], "PR-", width=3)

    def next_purchase_order_id(self) -> str:
        return next_id(list(self.purchase_orders), "PO-", start=3000)

    def add_purchase_order(
        self,
        *,
        supplier_id: str,
        order_date: date,
        lines: list[PurchaseOrderLine],
    ) -> PurchaseOrder:
        po = PurchaseOrder(
            po_id=self.next_purchase_order_id(),
            supplier_id=supplier_id,
            order_date=order_date,
            status="open",
            lines=lines,
        )
        self.purchase_orders[po.po_id] = po
        self.session.last_purchase_order_id = po.po_id
        return po
