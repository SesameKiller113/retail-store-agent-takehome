from __future__ import annotations

import os

from .errors import UserFacingError
from .models import Action, ToolResult
from .planner import FallbackPlanner, OpenAIPlanner, Planner
from .store import RetailStore
from .tools import RetailTools
from .money import format_money, to_decimal


class RetailAgent:
    def __init__(self, store: RetailStore, *, planner: Planner | None = None):
        self.store = store
        self.tools = RetailTools(store)
        self.fallback_planner = FallbackPlanner(store)
        self.primary_planner = planner or OpenAIPlanner(store)

    def handle(self, user_message: str) -> str:
        user_message = user_message.strip()
        if not user_message:
            return "Type an instruction, or 'exit' to quit."
        actions = self.primary_planner.plan(user_message)
        if not actions:
            actions = self.fallback_planner.plan(user_message)
        else:
            actions = self._merge_planner_actions(
                primary_actions=actions,
                fallback_actions=self.fallback_planner.plan(user_message),
            )
        if not actions:
            answer = (
                "I could not map that to a store action yet. Try a sale, return, promotion, "
                "reorder, purchase-order receipt, margin report, or stock-out report."
            )
            self.store.session.remember_turn(user_message, answer)
            return answer

        messages: list[str] = []
        try:
            for action in actions[:6]:
                result = self._execute(action)
                messages.append(self._format_result(action.name, result))
        except UserFacingError as exc:
            messages.append(str(exc))
        except Exception:  # noqa: BLE001 - CLI must not expose stack traces or secrets by default.
            if os.getenv("RETAIL_AGENT_DEBUG") == "1":
                raise
            messages.append("I hit an internal error while handling that instruction. Try a more specific request.")
        answer = "\n\n".join(message for message in messages if message)
        self.store.session.remember_turn(user_message, answer)
        return answer

    def _execute(self, action: Action) -> ToolResult:
        if not isinstance(action.args, dict):
            raise UserFacingError(f"Invalid arguments for {action.name}.")
        return self.tools.dispatch(action.name, action.args)

    @staticmethod
    def _merge_planner_actions(
        *,
        primary_actions: list[Action],
        fallback_actions: list[Action],
    ) -> list[Action]:
        primary_by_name: dict[str, Action] = {}
        for action in primary_actions:
            primary_by_name.setdefault(action.name, action)

        supplemented: list[Action] = []
        used_names: set[str] = set()
        for action in fallback_actions:
            primary_action = primary_by_name.get(action.name)
            if primary_action is None:
                supplemented.append(action)
            elif action.name == "return_items" and RetailAgent._has_item_level_conditions(action):
                supplemented.append(action)
            else:
                supplemented.append(primary_action)
            used_names.add(action.name)

        for action in primary_actions:
            if action.name not in used_names:
                supplemented.append(action)
                used_names.add(action.name)
        return supplemented

    @staticmethod
    def _has_item_level_conditions(action: Action) -> bool:
        items = action.args.get("items") if isinstance(action.args, dict) else None
        if not isinstance(items, list):
            return False
        conditions = {
            item.get("condition")
            for item in items
            if isinstance(item, dict) and item.get("condition") in {"good", "damaged"}
        }
        return len(conditions) > 1

    def _format_result(self, action_name: str, result: ToolResult) -> str:
        if action_name == "ring_up_sale":
            lines = [result.message]
            for line in result.data.get("lines", []):
                lines.append(
                    "  - "
                    f"{line['quantity']} x {line['product']} ({line['sku']}) "
                    f"@ {format_money(to_decimal(line['paid_unit_price']))} = "
                    f"{format_money(to_decimal(line['line_total']))}; "
                    f"{line['on_hand_after']} left"
                )
            return "\n".join(lines)
        if action_name == "return_items":
            lines = [result.message]
            for row in result.data.get("returns", []):
                lines.append(
                    "  - "
                    f"{row['quantity']} x {row['product']} ({row['condition']}): "
                    f"refund {format_money(to_decimal(row['refund_amount']))}; "
                    f"{row['on_hand_after']} on hand"
                )
            return "\n".join(lines)
        if action_name == "reorder_low_stock":
            lines = [result.message]
            for po in result.data.get("purchase_orders", []):
                lines.append(f"  - {po['po_id']} from {po['supplier']}")
                for line in po["lines"]:
                    lines.append(
                        "    "
                        f"{line['quantity_ordered']} x {line['product']} ({line['sku']}) "
                        f"@ {format_money(to_decimal(line['unit_cost']))}, "
                        f"{line['lead_time_days']} day lead time"
                    )
            return "\n".join(lines)
        if action_name == "receive_purchase_order":
            return result.message + f" On hand is now {result.data['on_hand_after']}."
        return result.message
