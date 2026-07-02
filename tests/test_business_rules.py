from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from retail_agent.cli import main
from retail_agent.agent import RetailAgent
from retail_agent.models import Action
from retail_agent.planner import FallbackPlanner, Planner
from retail_agent.store import RetailStore
from retail_agent.tools import RetailTools


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"


COMPLEX_CHAIN_PROMPT = (
    "Set up a fifteen percent off promotion for all goods from 2026-06-20 through 2026-06-22, "
    "then ring up two Canvas Totes and three Ceramic Mugs for Marcus Reed paying card dated 2026-06-21, "
    "then tell me what is about to stock out."
)
SUPER_CHAIN_PROMPT = (
    "Set up twenty percent off all hoodies from 2026-06-20 through 2026-06-22, "
    "ring up one Navy Large hoodie and two Canvas Totes for Sarah Chen paying card dated 2026-06-21, "
    "then reorder anything below its reorder point, then show me the stockout risk."
)


def load_store() -> RetailStore:
    return RetailStore.load(DATA_DIR)


class PlannerMissingReport(Planner):
    def plan(self, user_message: str) -> list[Action]:
        return [
            Action(
                "create_promotion",
                {
                    "percent_off": 15,
                    "scope_type": "category",
                    "scope": "goods",
                    "start_date": "2026-06-20",
                    "end_date": "2026-06-22",
                    "description": "15% off goods",
                },
            ),
            Action(
                "ring_up_sale",
                {
                    "items": [
                        {"product_name": "Canvas Tote", "quantity": 2},
                        {"product_name": "Ceramic Mug", "quantity": 3},
                    ],
                    "customer_name": "Marcus Reed",
                    "payment_method": "card",
                    "sale_date": "2026-06-21",
                },
            ),
        ]


class PlannerMissingSale(Planner):
    def plan(self, user_message: str) -> list[Action]:
        return [
            Action(
                "create_promotion",
                {
                    "percent_off": 15,
                    "scope_type": "category",
                    "scope": "goods",
                    "start_date": "2026-06-20",
                    "end_date": "2026-06-22",
                    "description": "15% off all goods",
                },
            ),
            Action("stockout_risk_report", {}),
        ]


class PlannerAllDamagedMixedReturn(Planner):
    def plan(self, user_message: str) -> list[Action]:
        return [
            Action(
                "return_items",
                {
                    "order_id": "O-1016",
                    "items": [
                        {"product_name": "Canvas Tote", "quantity": 1},
                        {"product_name": "Ceramic Mug", "quantity": 1},
                    ],
                    "condition": "damaged",
                },
            )
        ]


class BusinessRuleTests(unittest.TestCase):
    def test_sale_prices_from_promotions_and_decrements_inventory(self) -> None:
        store = load_store()
        tools = RetailTools(store)
        result = tools.ring_up_sale(
            items=[
                {"product_name": "Classic Tee", "color": "Blue", "size": "Medium", "quantity": 2},
                {"product_name": "Canvas Tote", "quantity": 1},
            ],
            customer_name=None,
            payment_method="cash",
            sale_date="today",
        )

        self.assertTrue(result.ok)
        self.assertEqual(result.data["total"], "68.00")
        self.assertEqual(store.inventory["TEE-BLU-M"].on_hand_qty, 20)
        self.assertEqual(store.inventory["TOTE"].on_hand_qty, 3)

    def test_insufficient_stock_is_rejected_without_inventory_change(self) -> None:
        store = load_store()
        tools = RetailTools(store)

        with self.assertRaisesRegex(Exception, "only 4 on hand"):
            tools.ring_up_sale(items=[{"product_name": "Canvas Tote", "quantity": 10}])
        self.assertEqual(store.inventory["TOTE"].on_hand_qty, 4)

    def test_returns_refund_actual_paid_and_restock_only_good_items(self) -> None:
        store = load_store()
        tools = RetailTools(store)

        good = tools.return_items(
            order_id="O-1006",
            items=[{"product_name": "hoodie", "color": "Navy", "size": "Large", "quantity": 1}],
            condition="good",
            return_date="today",
        )
        self.assertEqual(good.data["total_refund"], "54.00")
        self.assertEqual(store.inventory["HOOD-NVY-L"].on_hand_qty, 7)

        damaged = tools.return_items(
            order_id="O-1006",
            items=[{"product_name": "Canvas Tote", "quantity": 1}],
            condition="damaged",
            return_date="today",
        )
        self.assertEqual(damaged.data["total_refund"], "16.20")
        self.assertEqual(store.inventory["TOTE"].on_hand_qty, 4)

    def test_multi_item_return_validates_before_mutating_state(self) -> None:
        store = load_store()
        tools = RetailTools(store)
        original_return_count = len(store.returns)
        original_hoodie_qty = store.inventory["HOOD-NVY-L"].on_hand_qty

        with self.assertRaisesRegex(Exception, "does not contain SKU"):
            tools.return_items(
                order_id="O-1006",
                items=[
                    {"product_name": "hoodie", "color": "Navy", "size": "Large", "quantity": 1},
                    {"product_name": "Ceramic Mug", "quantity": 1},
                ],
                condition="good",
                return_date="today",
            )

        self.assertEqual(len(store.returns), original_return_count)
        self.assertEqual(store.inventory["HOOD-NVY-L"].on_hand_qty, original_hoodie_qty)

    def test_mixed_condition_return_restocks_only_good_items(self) -> None:
        store = load_store()
        tools = RetailTools(store)
        sale = tools.ring_up_sale(
            items=[
                {"product_name": "Canvas Tote", "quantity": 1},
                {"product_name": "Ceramic Mug", "quantity": 1},
            ],
            customer_name="Sarah Chen",
            payment_method="cash",
        )

        result = tools.return_items(
            order_id=sale.data["order_id"],
            items=[
                {"product_name": "Canvas Tote", "quantity": 1, "condition": "damaged"},
                {"product_name": "Ceramic Mug", "quantity": 1, "condition": "good"},
            ],
        )

        self.assertEqual(result.data["total_refund"], "30.00")
        self.assertEqual(store.inventory["TOTE"].on_hand_qty, 3)
        self.assertEqual(store.inventory["MUG"].on_hand_qty, 30)
        self.assertEqual([row["condition"] for row in result.data["returns"]], ["damaged", "good"])

    def test_promotions_apply_inclusive_window_and_do_not_stack(self) -> None:
        store = load_store()
        tools = RetailTools(store)
        tools.create_promotion(
            percent_off=20,
            scope_type="product",
            scope="hoodies",
            start_date="2026-06-20",
            end_date="2026-06-22",
        )
        sale = tools.ring_up_sale(
            items=[{"product_name": "hoodie", "color": "Gray", "size": "Medium", "quantity": 1}],
            sale_date="2026-06-21",
        )

        self.assertEqual(sale.data["total"], "48.00")
        self.assertEqual(sale.data["lines"][0]["unit_price"], "48.00")

    def test_reorder_uses_lowest_cost_supplier_within_ten_days(self) -> None:
        store = load_store()
        tools = RetailTools(store)

        result = tools.reorder_low_stock(order_date="today")

        purchase_orders = result.data["purchase_orders"]
        self.assertEqual(len(purchase_orders), 1)
        self.assertEqual(purchase_orders[0]["supplier"], "Northwind Supply")
        self.assertEqual(purchase_orders[0]["lines"][0]["sku"], "TOTE")
        self.assertEqual(purchase_orders[0]["lines"][0]["unit_cost"], "7.00")

    def test_receive_purchase_order_creates_implied_open_po_and_receives_partial(self) -> None:
        store = load_store()
        tools = RetailTools(store)

        result = tools.receive_purchase_order(
            supplier_name="Northwind",
            product_name="Canvas Totes",
            ordered_qty=50,
            received_qty=40,
            received_date="today",
        )

        self.assertEqual(result.data["quantity_open"], 10)
        self.assertEqual(result.data["on_hand_after"], 44)
        self.assertEqual(store.purchase_orders[result.data["po_id"]].status, "open")

    def test_margin_and_stockout_reports_match_business_rules(self) -> None:
        store = load_store()
        tools = RetailTools(store)

        margin = tools.top_products_by_margin(period="last_month", limit=5)
        rows = margin.data["products"]
        self.assertEqual([row["product"] for row in rows], ["Classic Tee", "Pullover Hoodie", "Wool Socks", "Canvas Tote", "Ceramic Mug"])
        self.assertEqual(rows[0]["margin"], "420.00")

        stockout = tools.stockout_risk_report()
        self.assertEqual(stockout.data["products"][0]["product"], "Canvas Tote")
        self.assertEqual(stockout.data["products"][0]["days_cover"], "12.0")


class AgentPromptTests(unittest.TestCase):
    def make_agent(self) -> RetailAgent:
        store = load_store()
        return RetailAgent(store, planner=FallbackPlanner(store))

    def test_visible_sale_prompt(self) -> None:
        answer = self.make_agent().handle(
            "Ring up two Classic Tees, Blue Medium, and one Canvas Tote for a walk-in paying cash, dated today."
        )
        self.assertIn("Created order O-1016", answer)
        self.assertIn("$68.00 paid by cash", answer)

    def test_visible_ambiguous_prompt_asks_for_variant(self) -> None:
        answer = self.make_agent().handle("Ring up a hoodie in medium for Sarah Chen.")
        self.assertIn("Please specify the variant", answer)
        self.assertIn("Pullover Hoodie Gray M", answer)
        self.assertIn("Pullover Hoodie Navy M", answer)

    def test_visible_promotion_then_sale_prompt(self) -> None:
        answer = self.make_agent().handle(
            "Put all hoodies on 20% off from 2026-06-20 to 2026-06-22, "
            "then ring up one Gray Medium hoodie dated 2026-06-21 and tell me the price."
        )
        self.assertIn("Created promotion PR-002", answer)
        self.assertIn("@ $48.00 = $48.00", answer)

    def test_followup_refund_that_uses_session_memory(self) -> None:
        agent = self.make_agent()
        sale = agent.handle("Ring up one Canvas Tote for a walk-in paying cash.")
        self.assertIn("Created order O-1016", sale)
        refund = agent.handle("now refund that")
        self.assertIn("Processed return for order O-1016", refund)
        self.assertIn("refund $18.00", refund)

    def test_stockout_synonym_prompt(self) -> None:
        answer = self.make_agent().handle("How much inventory is at risk of stocking out?")
        self.assertIn("Products about to stock out", answer)
        self.assertIn("Canvas Tote", answer)

    def test_profitable_products_synonym_prompt(self) -> None:
        answer = self.make_agent().handle("Show me the five most profitable products for May 2026.")
        self.assertIn("Top 5 products by margin", answer)
        self.assertIn("Classic Tee: margin $420.00", answer)

    def test_create_sale_synonym_prompt(self) -> None:
        answer = self.make_agent().handle("Create a 15% off sale for all apparel from 2026-06-20 to 2026-06-25.")
        self.assertIn("Created promotion PR-002", answer)
        self.assertIn("15% off apparel", answer)

    def test_worded_weekend_discount_prompt(self) -> None:
        answer = self.make_agent().handle(
            "Could you please set up a weekend discount: fifteen percent off goods "
            "from 2026-06-20 through 2026-06-22?"
        )
        self.assertIn("Created promotion PR-002", answer)
        self.assertIn("15% off goods", answer)

    def test_complex_chain_includes_sale_and_stockout_report(self) -> None:
        answer = self.make_agent().handle(COMPLEX_CHAIN_PROMPT)
        self.assertIn("Created promotion PR-002", answer)
        self.assertIn("Created order O-1016 for Marcus Reed: $61.20 paid by card", answer)
        self.assertIn("2 x Canvas Tote (TOTE) @ $15.30 = $30.60", answer)
        self.assertIn("3 x Ceramic Mug (MUG) @ $10.20 = $30.60", answer)
        self.assertIn("Products about to stock out", answer)
        self.assertIn("Canvas Tote", answer)

    def test_complex_chain_with_comma_sale_and_reorder(self) -> None:
        answer = self.make_agent().handle(SUPER_CHAIN_PROMPT)
        self.assertIn("Created promotion PR-002", answer)
        self.assertIn("Created order O-1016 for Sarah Chen: $84.00 paid by card", answer)
        self.assertIn("1 x Pullover Hoodie Navy L (HOOD-NVY-L) @ $48.00 = $48.00", answer)
        self.assertIn("2 x Canvas Tote (TOTE) @ $18.00 = $36.00", answer)
        self.assertIn("Created 1 purchase order(s) covering 2 low-stock SKU(s).", answer)
        self.assertIn("Products about to stock out", answer)
        self.assertLess(answer.index("Created promotion"), answer.index("Created order"))
        self.assertLess(answer.index("Created order"), answer.index("Created 1 purchase order"))
        self.assertLess(answer.index("Created 1 purchase order"), answer.index("Products about to stock out"))

    def test_primary_planner_missing_report_is_supplemented_safely(self) -> None:
        store = load_store()
        agent = RetailAgent(store, planner=PlannerMissingReport())
        answer = agent.handle(COMPLEX_CHAIN_PROMPT)
        self.assertIn("Created promotion PR-002", answer)
        self.assertIn("Created order O-1016 for Marcus Reed: $61.20 paid by card", answer)
        self.assertIn("Products about to stock out", answer)

    def test_primary_planner_missing_sale_is_supplemented_in_order(self) -> None:
        store = load_store()
        agent = RetailAgent(store, planner=PlannerMissingSale())
        answer = agent.handle(COMPLEX_CHAIN_PROMPT)
        self.assertIn("Created promotion PR-002", answer)
        self.assertIn("Created order O-1016 for Marcus Reed: $61.20 paid by card", answer)
        self.assertIn("Products about to stock out", answer)
        self.assertLess(answer.index("Created promotion"), answer.index("Created order"))
        self.assertLess(answer.index("Created order"), answer.index("Products about to stock out"))

    def test_mixed_condition_followup_return(self) -> None:
        agent = self.make_agent()
        sale = agent.handle("Ring up one Canvas Tote and one Ceramic Mug for Sarah Chen paying cash dated today.")
        self.assertIn("Created order O-1016", sale)
        refund = agent.handle("now refund that, but the tote is damaged and the mug is good")
        self.assertIn("Processed return for order O-1016: refund $30.00", refund)
        self.assertIn("1 x Canvas Tote (damaged): refund $18.00; 3 on hand", refund)
        self.assertIn("1 x Ceramic Mug (good): refund $12.00; 30 on hand", refund)

    def test_primary_planner_mixed_condition_return_is_corrected(self) -> None:
        store = load_store()
        tools = RetailTools(store)
        sale = tools.ring_up_sale(
            items=[
                {"product_name": "Canvas Tote", "quantity": 1},
                {"product_name": "Ceramic Mug", "quantity": 1},
            ],
            customer_name="Sarah Chen",
            payment_method="cash",
        )
        self.assertEqual(sale.data["order_id"], "O-1016")
        agent = RetailAgent(store, planner=PlannerAllDamagedMixedReturn())
        refund = agent.handle("now refund that, but the tote is damaged and the mug is good")
        self.assertIn("1 x Canvas Tote (damaged): refund $18.00; 3 on hand", refund)
        self.assertIn("1 x Ceramic Mug (good): refund $12.00; 30 on hand", refund)


class CliTests(unittest.TestCase):
    def test_check_openai_without_key_returns_failure_code(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(main(["--check-openai"]), 1)


if __name__ == "__main__":
    unittest.main()
