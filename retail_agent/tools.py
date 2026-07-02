from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from .errors import NotFoundError, ValidationError
from .models import (
    LAST_MONTH_END,
    LAST_MONTH_START,
    Order,
    OrderLine,
    Promotion,
    PurchaseOrderLine,
    ReturnRecord,
    ToolResult,
)
from .money import apply_percent_off, format_money, round_money, to_decimal
from .store import RetailStore
from .utils import coerce_percent, parse_date, require_positive_int


class RetailTools:
    def __init__(self, store: RetailStore):
        self.store = store

    def current_unit_price(self, sku: str, sale_date: date) -> Decimal:
        product = self.store.products[sku]
        best_price = product.retail_price
        for promo in self.store.promotions:
            if promo.type != "percent_off":
                continue
            if not (promo.start_date <= sale_date <= promo.end_date):
                continue
            if promo.scope_type == "product" and promo.scope_ref != product.product_id:
                continue
            if promo.scope_type == "category" and promo.scope_ref != product.category:
                continue
            best_price = min(best_price, apply_percent_off(product.retail_price, promo.value))
        return round_money(best_price)

    def paid_unit_price(self, order: Order, line: OrderLine) -> Decimal:
        discount = Decimal("1") - (order.order_discount_pct / Decimal("100"))
        return round_money(line.unit_price * discount)

    def ring_up_sale(
        self,
        *,
        items: list[dict[str, Any]],
        customer_name: str | None = None,
        payment_method: str = "card",
        sale_date: str | date | None = None,
        order_discount_pct: object = 0,
    ) -> ToolResult:
        if not items:
            raise ValidationError("A sale must include at least one item.")
        sale_day = parse_date(sale_date)
        discount_pct = coerce_percent(order_discount_pct, field_name="order_discount_pct")
        payment = (payment_method or "card").strip().lower()
        if payment not in {"cash", "card"}:
            raise ValidationError("payment_method must be 'cash' or 'card'.")
        customer_id = self.store.resolve_customer_id(customer_name)

        resolved_lines: list[tuple[str, int]] = []
        requested_by_sku: dict[str, int] = defaultdict(int)
        for item in items:
            quantity = require_positive_int(item.get("quantity", 1), field_name="quantity")
            sku = self.store.resolve_sku(
                sku=item.get("sku"),
                product_query=item.get("product_name") or item.get("product_query"),
                color=item.get("color"),
                size=item.get("size"),
            )
            resolved_lines.append((sku, quantity))
            requested_by_sku[sku] += quantity

        for sku, quantity in requested_by_sku.items():
            on_hand = self.store.inventory[sku].on_hand_qty
            if quantity > on_hand:
                product = self.store.products[sku]
                raise ValidationError(
                    f"Cannot ring up {quantity} x {product.display_name}; only {on_hand} on hand."
                )

        order_id = self.store.next_order_id()
        order = Order(
            order_id=order_id,
            order_date=sale_day,
            customer_id=customer_id,
            order_discount_pct=discount_pct,
            payment_method=payment,
        )
        self.store.orders[order_id] = order

        line_summaries: list[dict[str, Any]] = []
        subtotal = Decimal("0.00")
        total = Decimal("0.00")
        for line_no, (sku, quantity) in enumerate(resolved_lines, start=1):
            unit_price = self.current_unit_price(sku, sale_day)
            line = OrderLine(
                order_id=order_id,
                line_no=line_no,
                sku=sku,
                quantity=quantity,
                unit_price=unit_price,
            )
            self.store.order_lines.append(line)
            self.store.inventory[sku].on_hand_qty -= quantity
            paid_unit = self.paid_unit_price(order, line)
            product = self.store.products[sku]
            subtotal += unit_price * quantity
            total += paid_unit * quantity
            line_summaries.append(
                {
                    "sku": sku,
                    "product": product.display_name,
                    "quantity": quantity,
                    "unit_price": str(unit_price),
                    "paid_unit_price": str(paid_unit),
                    "line_total": str(round_money(paid_unit * quantity)),
                    "on_hand_after": self.store.inventory[sku].on_hand_qty,
                }
            )

        self.store.session.last_order_id = order_id
        customer_label = self.store.customers[customer_id].name if customer_id else "walk-in"
        message = (
            f"Created order {order_id} for {customer_label}: "
            f"{format_money(round_money(total))} paid by {payment}."
        )
        return ToolResult(
            ok=True,
            message=message,
            data={
                "order_id": order_id,
                "customer_id": customer_id,
                "payment_method": payment,
                "order_date": sale_day.isoformat(),
                "subtotal": str(round_money(subtotal)),
                "total": str(round_money(total)),
                "lines": line_summaries,
            },
        )

    def return_items(
        self,
        *,
        order_id: str | None = None,
        items: list[dict[str, Any]] | None = None,
        condition: str = "good",
        return_date: str | date | None = None,
    ) -> ToolResult:
        target_order_id = order_id or self.store.session.last_order_id
        if not target_order_id:
            raise ValidationError("I need an order_id to process a return.")
        if target_order_id not in self.store.orders:
            raise NotFoundError(f"Order {target_order_id} was not found.")
        return_day = parse_date(return_date)
        normalized_condition = condition.strip().lower()
        if normalized_condition not in {"good", "damaged"}:
            raise ValidationError("condition must be 'good' or 'damaged'.")

        order = self.store.orders[target_order_id]
        order_lines = [line for line in self.store.order_lines if line.order_id == target_order_id]
        if not order_lines:
            raise ValidationError(f"Order {target_order_id} has no returnable lines.")
        if not items:
            items = [{"sku": line.sku, "quantity": line.quantity} for line in order_lines]

        requested_entries: list[tuple[str, int, str]] = []
        requested_by_sku: dict[str, int] = defaultdict(int)
        for item in items:
            quantity = require_positive_int(item.get("quantity", 1), field_name="quantity")
            sku = self.store.resolve_sku(
                sku=item.get("sku"),
                product_query=item.get("product_name") or item.get("product_query"),
                color=item.get("color"),
                size=item.get("size"),
            )
            item_condition = (item.get("condition") or normalized_condition).strip().lower()
            if item_condition not in {"good", "damaged"}:
                raise ValidationError("item condition must be 'good' or 'damaged'.")
            requested_entries.append((sku, quantity, item_condition))
            requested_by_sku[sku] += quantity

        validated_returns: list[tuple[str, int, str, Decimal]] = []
        allocated_by_sku: dict[str, int] = defaultdict(int)
        for sku, quantity in requested_by_sku.items():
            matching_lines = [line for line in order_lines if line.sku == sku]
            if not matching_lines:
                raise ValidationError(f"Order {target_order_id} does not contain SKU {sku}.")
            sold_qty = sum(line.quantity for line in matching_lines)
            already_returned = sum(
                record.quantity
                for record in self.store.returns
                if record.order_id == target_order_id and record.sku == sku
            )
            refundable_qty = sold_qty - already_returned
            if quantity > refundable_qty:
                raise ValidationError(
                    f"Only {refundable_qty} units of {sku} remain refundable on {target_order_id}."
                )

        for sku, quantity, item_condition in requested_entries:
            matching_lines = [line for line in order_lines if line.sku == sku]
            already_returned = sum(
                record.quantity
                for record in self.store.returns
                if record.order_id == target_order_id and record.sku == sku
            )
            refund_for_sku = self._refund_amount_for_return(
                order=order,
                lines=matching_lines,
                quantity=quantity,
                already_returned=already_returned + allocated_by_sku[sku],
            )
            allocated_by_sku[sku] += quantity
            validated_returns.append((sku, quantity, item_condition, refund_for_sku))

        results: list[dict[str, Any]] = []
        total_refund = Decimal("0.00")
        returned_conditions: set[str] = set()
        for sku, quantity, item_condition, refund_for_sku in validated_returns:
            return_id = self.store.next_return_id()
            record = ReturnRecord(
                return_id=return_id,
                return_date=return_day,
                order_id=target_order_id,
                sku=sku,
                quantity=quantity,
                condition=item_condition,
                refund_amount=refund_for_sku,
            )
            self.store.returns.append(record)
            if item_condition == "good":
                self.store.inventory[sku].on_hand_qty += quantity
            total_refund += refund_for_sku
            returned_conditions.add(item_condition)
            self.store.session.last_return_id = return_id
            product = self.store.products[sku]
            results.append(
                {
                    "return_id": return_id,
                    "sku": sku,
                    "product": product.display_name,
                    "quantity": quantity,
                    "condition": item_condition,
                    "refund_amount": str(refund_for_sku),
                    "on_hand_after": self.store.inventory[sku].on_hand_qty,
                }
            )

        message = (
            f"Processed return for order {target_order_id}: "
            f"refund {format_money(round_money(total_refund))}."
        )
        if "damaged" in returned_conditions:
            message += " Damaged items were not added back to sellable inventory."
        return ToolResult(
            ok=True,
            message=message,
            data={
                "order_id": target_order_id,
                "return_date": return_day.isoformat(),
                "condition": normalized_condition if len(returned_conditions) == 1 else "mixed",
                "total_refund": str(round_money(total_refund)),
                "returns": results,
            },
        )

    def create_promotion(
        self,
        *,
        percent_off: object,
        start_date: str | date,
        end_date: str | date,
        scope_type: str = "product",
        scope: str | None = None,
        description: str | None = None,
    ) -> ToolResult:
        percent = coerce_percent(percent_off, field_name="percent_off")
        if percent <= 0:
            raise ValidationError("percent_off must be greater than zero.")
        start = parse_date(start_date)
        end = parse_date(end_date)
        if end < start:
            raise ValidationError("Promotion end_date cannot be before start_date.")
        normalized_scope_type = scope_type.strip().lower()
        if normalized_scope_type == "product":
            scope_ref = self.store.resolve_product_id(scope or "")
            scope_label = self.store.product_name_for_id(scope_ref)
        elif normalized_scope_type == "category":
            scope_ref = (scope or "").strip().lower()
            categories = {product.category for product in self.store.products.values()}
            if scope_ref not in categories:
                raise NotFoundError(f"Unknown category '{scope}'. Valid categories: {', '.join(sorted(categories))}.")
            scope_label = scope_ref
        else:
            raise ValidationError("scope_type must be 'product' or 'category'.")

        promo = Promotion(
            promo_id=self.store.next_promo_id(),
            description=description
            or f"{percent.normalize()}% off {scope_label} from {start.isoformat()} to {end.isoformat()}",
            type="percent_off",
            value=percent,
            scope_type=normalized_scope_type,
            scope_ref=scope_ref,
            start_date=start,
            end_date=end,
        )
        self.store.promotions.append(promo)
        return ToolResult(
            ok=True,
            message=(
                f"Created promotion {promo.promo_id}: {promo.description} "
                f"({start.isoformat()} through {end.isoformat()})."
            ),
            data={
                "promo_id": promo.promo_id,
                "scope_type": promo.scope_type,
                "scope_ref": promo.scope_ref,
                "percent_off": str(promo.value),
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
            },
        )

    def reorder_low_stock(self, *, order_date: str | date | None = None) -> ToolResult:
        order_day = parse_date(order_date)
        lines_by_supplier: dict[str, list[PurchaseOrderLine]] = defaultdict(list)
        for sku, inventory in sorted(self.store.inventory.items()):
            if inventory.on_hand_qty > inventory.reorder_point:
                continue
            product = self.store.products[sku]
            offer = self.store.best_restock_offer(product.product_id)
            lines_by_supplier[offer.supplier_id].append(
                PurchaseOrderLine(
                    sku=sku,
                    product_id=product.product_id,
                    quantity_ordered=inventory.reorder_qty,
                    quantity_received=0,
                    unit_cost=offer.unit_cost,
                    lead_time_days=offer.lead_time_days,
                )
            )

        if not lines_by_supplier:
            return ToolResult(ok=True, message="Nothing is at or below its reorder point.", data={"purchase_orders": []})

        purchase_orders = []
        for supplier_id, lines in sorted(lines_by_supplier.items()):
            po = self.store.add_purchase_order(supplier_id=supplier_id, order_date=order_day, lines=lines)
            supplier = self.store.suppliers[supplier_id]
            purchase_orders.append(
                {
                    "po_id": po.po_id,
                    "supplier": supplier.supplier_name,
                    "lines": [
                        {
                            "sku": line.sku,
                            "product": self.store.products[line.sku].display_name,
                            "quantity_ordered": line.quantity_ordered,
                            "unit_cost": str(line.unit_cost),
                            "lead_time_days": line.lead_time_days,
                        }
                        for line in lines
                    ],
                }
            )
        count = sum(len(po["lines"]) for po in purchase_orders)
        return ToolResult(
            ok=True,
            message=f"Created {len(purchase_orders)} purchase order(s) covering {count} low-stock SKU(s).",
            data={"purchase_orders": purchase_orders},
        )

    def receive_purchase_order(
        self,
        *,
        supplier_name: str,
        product_name: str,
        ordered_qty: object,
        received_qty: object,
        received_date: str | date | None = None,
        sku: str | None = None,
        color: str | None = None,
        size: str | None = None,
    ) -> ToolResult:
        received_day = parse_date(received_date)
        supplier_id = self.store.resolve_supplier_id(supplier_name)
        quantity_ordered = require_positive_int(ordered_qty, field_name="ordered_qty")
        quantity_received = require_positive_int(received_qty, field_name="received_qty")
        target_sku = self.store.resolve_sku(sku=sku, product_query=product_name, color=color, size=size)
        product = self.store.products[target_sku]
        if quantity_received > quantity_ordered:
            raise ValidationError("received_qty cannot exceed ordered_qty.")

        matching_po = self._find_open_purchase_order(
            supplier_id=supplier_id,
            sku=target_sku,
            ordered_qty=quantity_ordered,
        )
        if matching_po is None:
            offer = self._supplier_offer_for_product(supplier_id, product.product_id)
            matching_po = self.store.add_purchase_order(
                supplier_id=supplier_id,
                order_date=received_day,
                lines=[
                    PurchaseOrderLine(
                        sku=target_sku,
                        product_id=product.product_id,
                        quantity_ordered=quantity_ordered,
                        quantity_received=0,
                        unit_cost=offer.unit_cost,
                        lead_time_days=offer.lead_time_days,
                    )
                ],
            )
        line = next(line for line in matching_po.lines if line.sku == target_sku)
        if quantity_received > line.quantity_open:
            raise ValidationError(
                f"Only {line.quantity_open} units remain open on purchase order {matching_po.po_id}."
            )
        line.quantity_received += quantity_received
        self.store.inventory[target_sku].on_hand_qty += quantity_received
        if all(po_line.quantity_open == 0 for po_line in matching_po.lines):
            matching_po.status = "closed"
        self.store.session.last_purchase_order_id = matching_po.po_id
        return ToolResult(
            ok=True,
            message=(
                f"Received {quantity_received} of {product.display_name} on {matching_po.po_id}. "
                f"{line.quantity_open} still open."
            ),
            data={
                "po_id": matching_po.po_id,
                "status": matching_po.status,
                "sku": target_sku,
                "received_date": received_day.isoformat(),
                "quantity_received": quantity_received,
                "quantity_open": line.quantity_open,
                "on_hand_after": self.store.inventory[target_sku].on_hand_qty,
            },
        )

    def top_products_by_margin(
        self,
        *,
        start_date: str | date | None = None,
        end_date: str | date | None = None,
        period: str | None = None,
        limit: object = 5,
    ) -> ToolResult:
        start, end = self._report_window(period=period, start_date=start_date, end_date=end_date)
        max_rows = require_positive_int(limit, field_name="limit", max_value=50)
        aggregates: dict[str, dict[str, Decimal | int | str]] = defaultdict(
            lambda: {"revenue": Decimal("0.00"), "cost": Decimal("0.00"), "units": 0}
        )
        orders_in_period = {
            order_id: order
            for order_id, order in self.store.orders.items()
            if start <= order.order_date <= end
        }
        for line in self.store.order_lines:
            order = orders_in_period.get(line.order_id)
            if order is None:
                continue
            product = self.store.products[line.sku]
            bucket = aggregates[product.product_id]
            bucket["revenue"] = bucket["revenue"] + (self.paid_unit_price(order, line) * line.quantity)
            bucket["cost"] = bucket["cost"] + (self.store.northwind_cost(product.product_id) * line.quantity)
            bucket["units"] = int(bucket["units"]) + line.quantity

        for record in self.store.returns:
            if not (start <= record.return_date <= end):
                continue
            product = self.store.products[record.sku]
            bucket = aggregates[product.product_id]
            bucket["revenue"] = bucket["revenue"] - record.refund_amount
            if record.condition == "good":
                bucket["cost"] = bucket["cost"] - (self.store.northwind_cost(product.product_id) * record.quantity)
                bucket["units"] = int(bucket["units"]) - record.quantity

        rows = []
        for product_id, values in aggregates.items():
            revenue = round_money(values["revenue"])  # type: ignore[arg-type]
            cost = round_money(values["cost"])  # type: ignore[arg-type]
            margin = round_money(revenue - cost)
            rows.append(
                {
                    "product_id": product_id,
                    "product": self.store.product_name_for_id(product_id),
                    "units_kept_sold": int(values["units"]),
                    "revenue": str(revenue),
                    "cost": str(cost),
                    "margin": str(margin),
                }
            )
        rows.sort(key=lambda row: (to_decimal(row["margin"]), to_decimal(row["revenue"])), reverse=True)
        rows = rows[:max_rows]
        lines = [
            f"{idx}. {row['product']}: margin {format_money(to_decimal(row['margin']))}"
            for idx, row in enumerate(rows, start=1)
        ]
        return ToolResult(
            ok=True,
            message=f"Top {len(rows)} products by margin from {start.isoformat()} to {end.isoformat()}:\n"
            + "\n".join(lines),
            data={"start_date": start.isoformat(), "end_date": end.isoformat(), "products": rows},
        )

    def stockout_risk_report(self) -> ToolResult:
        may_start = LAST_MONTH_START
        may_end = LAST_MONTH_END
        units_sold: dict[str, int] = defaultdict(int)
        for line in self.store.order_lines:
            order = self.store.orders[line.order_id]
            if may_start <= order.order_date <= may_end:
                product = self.store.products[line.sku]
                units_sold[product.product_id] += line.quantity

        rows = []
        for product_id in sorted(self.store.product_ids()):
            variants = self.store.variants_for_product(product_id)
            on_hand = sum(self.store.inventory[variant.sku].on_hand_qty for variant in variants)
            reorder_point = sum(self.store.inventory[variant.sku].reorder_point for variant in variants)
            variant_low = [
                variant.sku
                for variant in variants
                if self.store.inventory[variant.sku].on_hand_qty <= self.store.inventory[variant.sku].reorder_point
            ]
            monthly_units = units_sold.get(product_id, 0)
            if monthly_units == 0:
                days_cover = Decimal("999999")
            else:
                days_cover = Decimal(on_hand) / (Decimal(monthly_units) / Decimal("30"))
            below_reorder = on_hand <= reorder_point or bool(variant_low)
            low_cover = days_cover < Decimal("14")
            if below_reorder or low_cover:
                rows.append(
                    {
                        "product_id": product_id,
                        "product": self.store.product_name_for_id(product_id),
                        "on_hand": on_hand,
                        "reorder_point": reorder_point,
                        "monthly_units": monthly_units,
                        "days_cover": str(days_cover.quantize(Decimal("0.1")) if monthly_units else "n/a"),
                        "reasons": [
                            reason
                            for reason, include in [
                                ("at_or_below_reorder_point", below_reorder),
                                ("under_14_days_cover", low_cover),
                            ]
                            if include
                        ],
                        "low_skus": variant_low,
                    }
                )
        rows.sort(key=lambda row: Decimal("999999") if row["days_cover"] == "n/a" else Decimal(row["days_cover"]))
        if not rows:
            return ToolResult(ok=True, message="No products are about to stock out.", data={"products": []})
        lines = [
            f"{row['product']}: {row['on_hand']} on hand, {row['days_cover']} days of cover"
            for row in rows
        ]
        return ToolResult(
            ok=True,
            message="Products about to stock out:\n" + "\n".join(lines),
            data={"products": rows},
        )

    def dispatch(self, name: str, args: dict[str, Any]) -> ToolResult:
        handlers = {
            "ring_up_sale": self.ring_up_sale,
            "return_items": self.return_items,
            "create_promotion": self.create_promotion,
            "reorder_low_stock": self.reorder_low_stock,
            "receive_purchase_order": self.receive_purchase_order,
            "top_products_by_margin": self.top_products_by_margin,
            "stockout_risk_report": self.stockout_risk_report,
        }
        if name not in handlers:
            raise ValidationError(f"Unknown tool '{name}'.")
        return handlers[name](**args)

    def _find_open_purchase_order(
        self,
        *,
        supplier_id: str,
        sku: str,
        ordered_qty: int,
    ):
        for po in self.store.purchase_orders.values():
            if po.supplier_id != supplier_id or po.status != "open":
                continue
            for line in po.lines:
                if line.sku == sku and line.quantity_ordered == ordered_qty and line.quantity_open > 0:
                    return po
        return None

    def _supplier_offer_for_product(self, supplier_id: str, product_id: str):
        for offer in self.store.supplier_offers:
            if offer.supplier_id == supplier_id and offer.product_id == product_id:
                return offer
        supplier = self.store.suppliers[supplier_id]
        product_name = self.store.product_name_for_id(product_id)
        raise NotFoundError(f"{supplier.supplier_name} does not supply {product_name}.")

    def _refund_amount_for_return(
        self,
        *,
        order: Order,
        lines: list[OrderLine],
        quantity: int,
        already_returned: int,
    ) -> Decimal:
        remaining_to_skip = already_returned
        remaining_to_refund = quantity
        refund = Decimal("0.00")
        for line in sorted(lines, key=lambda item: item.line_no):
            if remaining_to_skip >= line.quantity:
                remaining_to_skip -= line.quantity
                continue
            available_on_line = line.quantity - remaining_to_skip
            remaining_to_skip = 0
            quantity_from_line = min(remaining_to_refund, available_on_line)
            refund += self.paid_unit_price(order, line) * quantity_from_line
            remaining_to_refund -= quantity_from_line
            if remaining_to_refund == 0:
                break
        return round_money(refund)

    @staticmethod
    def _report_window(
        *,
        period: str | None,
        start_date: str | date | None,
        end_date: str | date | None,
    ) -> tuple[date, date]:
        normalized_period = (period or "").strip().lower()
        if normalized_period in {"last_month", "last month", "may_2026", "may 2026"}:
            return LAST_MONTH_START, LAST_MONTH_END
        if start_date or end_date:
            start = parse_date(start_date)
            end = parse_date(end_date)
            if end < start:
                raise ValidationError("end_date cannot be before start_date.")
            return start, end
        return LAST_MONTH_START, LAST_MONTH_END
