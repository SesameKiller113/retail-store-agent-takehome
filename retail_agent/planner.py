from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Any

from .errors import UserFacingError
from .models import Action
from .schemas import FUNCTIONS, openai_tools
from .store import COLOR_ALIASES, SIZE_ALIASES, RetailStore
from .utils import normalize_text


NUMBER_WORDS = {
    "a": 1,
    "an": 1,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "twenty-five": 25,
    "twenty five": 25,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
    "one hundred": 100,
}
NUMBER_WORD_RE = "|".join(re.escape(word) for word in sorted(NUMBER_WORDS, key=len, reverse=True))
QUANTITY_RE = r"\d+|" + NUMBER_WORD_RE
PERCENT_RE = r"\d+(?:\.\d+)?|" + NUMBER_WORD_RE
DATE_RE = r"\d{4}-\d{2}-\d{2}"
DATE_SEPARATOR_RE = r"(?:to|through|thru|until|-|–|—)"
ALLOWED_ACTIONS = {function["name"] for function in FUNCTIONS}


class Planner:
    def plan(self, user_message: str) -> list[Action]:
        raise NotImplementedError


class OpenAIPlanner(Planner):
    def __init__(
        self,
        store: RetailStore,
        *,
        model: str | None = None,
        timeout_seconds: int = 20,
        require_success: bool = False,
    ):
        self.store = store
        self.model = model or os.getenv("OPENAI_MODEL", "gpt-5.5")
        self.timeout_seconds = timeout_seconds
        self.require_success = require_success

    @property
    def available(self) -> bool:
        return bool(os.getenv("OPENAI_API_KEY")) and os.getenv("RETAIL_AGENT_DISABLE_OPENAI") != "1"

    def plan(self, user_message: str) -> list[Action]:
        if not self.available:
            if self.require_success:
                raise UserFacingError("OpenAI is required, but OPENAI_API_KEY is not set or OpenAI is disabled.")
            return []
        payload = {
            "model": self.model,
            "messages": self._messages(user_message),
            "tools": openai_tools(),
            "tool_choice": "auto",
        }
        request = urllib.request.Request(
            "https://api.openai.com/v1/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                body = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            if self.require_success:
                raise UserFacingError(self._format_http_error(exc)) from exc
            return []
        except urllib.error.URLError as exc:
            if self.require_success:
                raise UserFacingError(self._format_url_error(exc)) from exc
            return []
        except (TimeoutError, OSError) as exc:
            if self.require_success:
                raise UserFacingError(f"OpenAI request failed before a response was received: {exc}") from exc
            return []
        try:
            data = json.loads(body)
            message = data["choices"][0]["message"]
            tool_calls = message.get("tool_calls") or []
        except (KeyError, IndexError, TypeError, json.JSONDecodeError):
            if self.require_success:
                raise UserFacingError("OpenAI returned an unexpected response shape.")
            return []
        actions: list[Action] = []
        for call in tool_calls[:6]:
            function = call.get("function") or {}
            name = function.get("name")
            if name not in ALLOWED_ACTIONS:
                continue
            try:
                args = json.loads(function.get("arguments") or "{}")
            except json.JSONDecodeError:
                continue
            if isinstance(args, dict):
                actions.append(Action(name=name, args=args))
        if self.require_success and not actions:
            raise UserFacingError("OpenAI responded, but did not return a valid retail tool call.")
        return actions

    def _format_http_error(self, exc: urllib.error.HTTPError) -> str:
        detail = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
            data = json.loads(body)
            error = data.get("error") or {}
            message = error.get("message")
            if message:
                detail = f": {message}"
        except Exception:  # noqa: BLE001 - diagnostics must stay best-effort and secret-free.
            detail = ""
        return f"OpenAI request failed with HTTP {exc.code}{detail}"

    @staticmethod
    def _format_url_error(exc: urllib.error.URLError) -> str:
        reason = getattr(exc, "reason", None)
        if reason:
            return f"OpenAI request failed before a response was received: {reason}"
        return "OpenAI request failed before a response was received."

    def _messages(self, user_message: str) -> list[dict[str, str]]:
        messages = [{"role": "system", "content": self._system_prompt()}]
        messages.extend(self.store.session.conversation[-8:])
        messages.append({"role": "user", "content": user_message})
        return messages

    def _system_prompt(self) -> str:
        catalog_lines = []
        for product in sorted(self.store.products.values(), key=lambda item: item.sku):
            bits = [product.sku, product.product_name]
            if product.color:
                bits.append(product.color)
            if product.size:
                bits.append(product.size)
            bits.append(f"retail ${product.retail_price}")
            catalog_lines.append(" - " + " | ".join(bits))
        customers = ", ".join(customer.name for customer in self.store.customers.values())
        return (
            "You are a retail store operations planner. Convert the user's instruction into one or more "
            "function calls. The code will execute the business rules, calculate prices, update inventory, "
            "and produce the final answer. Do not calculate money yourself unless selecting arguments. "
            "Always use a function call for store operations, inventory, sales, returns, promotions, "
            "purchasing, margin, profit, or stock-out questions. "
            "If a product variant is ambiguous, call the closest tool with the information provided; the "
            "tool will ask the user to clarify. Today is 2026-06-19. Last month is May 2026. "
            "Map 'most profitable', 'profit', and 'profit margin' reports to top_products_by_margin. "
            "Map 'inventory at risk', 'stocking out', 'running out', and 'stock-out risk' to "
            "stockout_risk_report. Map 'sale', 'discount', or '% off' setup requests to create_promotion. "
            "Known customers: "
            f"{customers}.\nCatalog:\n" + "\n".join(catalog_lines)
        )


class FallbackPlanner(Planner):
    def __init__(self, store: RetailStore):
        self.store = store

    def plan(self, user_message: str) -> list[Action]:
        text = user_message.strip()
        normalized = normalize_text(text)

        promo = self._parse_promotion(text)
        if promo:
            actions = [promo]
            sale_text = self._text_from_phrase(text, "ring up")
            if sale_text:
                actions.extend(self._parse_sale(sale_text))
            reorder = self._parse_reorder(text)
            if reorder:
                actions.append(reorder)
            self._append_requested_reports(actions, normalized)
            return actions

        if self._looks_like_receive(normalized):
            action = self._parse_receive_purchase_order(text)
            return [action] if action else []

        reorder = self._parse_reorder(text)
        if reorder:
            return [reorder]

        if self._looks_like_return(normalized):
            action = self._parse_return(text)
            return [action] if action else []

        if "ring up" in normalized:
            actions = self._parse_sale(text)
            self._append_requested_reports(actions, normalized)
            return actions

        if self._looks_like_profit_report(normalized):
            limit = self._extract_limit(normalized) or 5
            return [Action("top_products_by_margin", {"period": "last_month", "limit": limit})]

        if self._looks_like_stockout_report(normalized):
            return [Action("stockout_risk_report", {})]

        if ("refund that" in normalized or "return that" in normalized) and self.store.session.last_order_id:
            condition = "damaged" if "damaged" in normalized else "good"
            return [
                Action(
                    "return_items",
                    {
                        "order_id": self.store.session.last_order_id,
                        "condition": condition,
                        "return_date": self._extract_date(text),
                    },
                )
            ]
        return []

    def _parse_sale(self, text: str) -> list[Action]:
        items = self._parse_sale_items(text)
        if not items:
            return []
        args: dict[str, Any] = {
            "items": items,
            "payment_method": self._extract_payment(text),
            "sale_date": self._extract_date(text),
        }
        customer = self._extract_customer(text)
        if customer:
            args["customer_name"] = customer
        return [Action("ring_up_sale", args)]

    def _append_requested_reports(self, actions: list[Action], normalized: str) -> None:
        existing_names = {action.name for action in actions}
        if self._looks_like_stockout_report(normalized) and "stockout_risk_report" not in existing_names:
            actions.append(Action("stockout_risk_report", {}))
        if self._looks_like_profit_report(normalized) and "top_products_by_margin" not in existing_names:
            actions.append(
                Action(
                    "top_products_by_margin",
                    {"period": "last_month", "limit": self._extract_limit(normalized) or 5},
                )
            )

    def _parse_reorder(self, text: str) -> Action | None:
        normalized = normalize_text(text)
        if "reorder" not in normalized:
            return None
        if not any(marker in normalized for marker in ["reorder point", "below", "low stock"]):
            return None
        reorder_text = self._text_from_phrase(text, "reorder") or text
        return Action("reorder_low_stock", {"order_date": self._extract_date(reorder_text)})

    def _parse_sale_items(self, text: str) -> list[dict[str, Any]]:
        lower = text.lower()
        start = lower.find("ring up")
        if start == -1:
            return []
        fragment = text[start + len("ring up") :]
        fragment = self._truncate_sale_fragment(fragment)
        return self._parse_items_fragment(fragment)

    def _truncate_sale_fragment(self, fragment: str) -> str:
        lowered = fragment.lower()
        cut_positions = []
        customer = self._extract_customer(fragment)
        if customer:
            marker = f" for {customer.lower()}"
            pos = lowered.find(marker)
            if pos != -1:
                cut_positions.append(pos)
        for marker in [
            " for a walk-in",
            " for walk-in",
            " for a walk in",
            " for walk in",
            " paying ",
            " dated ",
            " then ",
            ", then",
            " reorder ",
            " tell me",
            " please",
            ".",
        ]:
            pos = lowered.find(marker)
            if pos != -1:
                cut_positions.append(pos)
        if cut_positions:
            fragment = fragment[: min(cut_positions)]
        return fragment.strip(" ,.-")

    def _parse_return(self, text: str) -> Action | None:
        normalized = normalize_text(text)
        condition = "damaged" if "damaged" in normalized else "good"
        order_match = re.search(r"\bO-\d+\b", text, flags=re.IGNORECASE)
        order_id = order_match.group(0).upper() if order_match else self.store.session.last_order_id
        conditioned_items = self._parse_conditioned_return_items(text)
        if "refund that" in normalized or "return that" in normalized:
            args: dict[str, Any] = {
                "order_id": order_id,
                "return_date": self._extract_date(text),
            }
            if conditioned_items:
                args["items"] = conditioned_items
            else:
                args["condition"] = condition
            return Action("return_items", args)
        if not order_id:
            return None
        item_match = re.search(
            r"(?:returning|return|refund)\s+(?P<body>.+?)\s+from\s+order\s+O-\d+",
            text,
            flags=re.IGNORECASE | re.DOTALL,
        )
        items = None
        if item_match:
            item_text = item_match.group("body").strip(" .,-")
            item_text = re.sub(r"^the\s+", "one ", item_text, flags=re.IGNORECASE)
            if not re.match(rf"^\s*(?:{QUANTITY_RE})\b", item_text, flags=re.IGNORECASE):
                item_text = "one " + item_text
            items = self._parse_items_fragment(item_text)
        if conditioned_items:
            items = conditioned_items
        return Action(
            "return_items",
            {
                "order_id": order_id,
                "items": items,
                "condition": condition,
                "return_date": self._extract_date(text),
            },
        )

    def _parse_conditioned_return_items(self, text: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for segment in re.split(r"\b(?:and|but)\b|,", text, flags=re.IGNORECASE):
            cleaned = segment.strip(" .,-")
            if not re.search(r"\b(good|damaged)\b", cleaned, flags=re.IGNORECASE):
                continue
            match = re.search(
                r"(?:the\s+)?(?P<body>.+?)\s+(?:is|are|was|were|came\s+back(?:\s+as)?)\s+(?P<condition>good|damaged)\b",
                cleaned,
                flags=re.IGNORECASE,
            )
            if not match:
                match = re.search(
                    r"(?:the\s+)?(?P<body>.+?)\s+(?P<condition>good|damaged)\b",
                    cleaned,
                    flags=re.IGNORECASE,
                )
            if not match:
                continue
            product_query = re.sub(
                r"^(now\s+)?(?:refund|return)\s+(?:that|it)?\s*",
                "",
                match.group("body").strip(),
                flags=re.IGNORECASE,
            )
            product_query = re.sub(r"^(the|a|an)\s+", "", product_query, flags=re.IGNORECASE).strip(" .,-")
            if not product_query:
                continue
            spec = self._item_spec_from_body(product_query)
            spec["quantity"] = 1
            spec["condition"] = match.group("condition").lower()
            items.append(spec)
        return items

    def _parse_promotion(self, text: str) -> Action | None:
        match = self._promotion_match(text)
        if not match:
            return None
        scope = re.sub(r"^(all|every)\s+", "", match.group("scope").strip(), flags=re.IGNORECASE)
        normalized_scope = normalize_text(scope)
        categories = {product.category for product in self.store.products.values()}
        scope_type = "category" if normalized_scope in categories else "product"
        return Action(
            "create_promotion",
            {
                "percent_off": self._numeric_phrase_value(match.group("pct")),
                "start_date": match.group("start"),
                "end_date": match.group("end"),
                "scope_type": scope_type,
                "scope": scope,
                "description": f"{self._numeric_phrase_value(match.group('pct'))}% off {scope}",
            },
        )

    @staticmethod
    def _promotion_match(text: str) -> re.Match[str] | None:
        patterns = [
            rf"put\s+(?P<scope>.+?)\s+on\s+(?P<pct>{PERCENT_RE})\s*(?:%|percent)\s+off\s+from\s+(?P<start>{DATE_RE})\s+{DATE_SEPARATOR_RE}\s+(?P<end>{DATE_RE})",
            rf"(?:create|add|set\s+up|start|make)\s+(?:a\s+)?(?P<pct>{PERCENT_RE})\s*(?:%|percent)\s+off\s+(?:sale|promotion|promo|discount)\s+(?:for|on)\s+(?P<scope>.+?)\s+from\s+(?P<start>{DATE_RE})\s+{DATE_SEPARATOR_RE}\s+(?P<end>{DATE_RE})",
            rf"(?:create|add|set\s+up|start|make)\s+(?:a\s+)?(?P<pct>{PERCENT_RE})\s*(?:%|percent)\s+off\s+(?:for|on)\s+(?P<scope>.+?)\s+from\s+(?P<start>{DATE_RE})\s+{DATE_SEPARATOR_RE}\s+(?P<end>{DATE_RE})",
            rf"(?P<pct>{PERCENT_RE})\s*(?:%|percent)\s+off\s+(?:sale|promotion|promo|discount\s+)?(?:for|on\s+)?(?P<scope>.+?)\s+from\s+(?P<start>{DATE_RE})\s+{DATE_SEPARATOR_RE}\s+(?P<end>{DATE_RE})",
        ]
        for pattern in patterns:
            match = re.search(pattern, text, flags=re.IGNORECASE | re.DOTALL)
            if match:
                return match
        return None

    def _parse_receive_purchase_order(self, text: str) -> Action | None:
        ordered_match = re.search(
            rf"purchase order for\s+(?P<ordered>\d+)\s+(?P<product>.+?)\s+from\s+(?P<supplier>.+?)(?:\s+is\s+open|\s+was\s+open|,|—|-| and )",
            text,
            flags=re.IGNORECASE | re.DOTALL,
        )
        received_match = re.search(r"(?P<received>\d+)\s+(?:arrived|received|came in)", text, flags=re.IGNORECASE)
        if not ordered_match or not received_match:
            return None
        return Action(
            "receive_purchase_order",
            {
                "ordered_qty": int(ordered_match.group("ordered")),
                "received_qty": int(received_match.group("received")),
                "product_name": ordered_match.group("product").strip(" .,-"),
                "supplier_name": ordered_match.group("supplier").strip(" .,-"),
                "received_date": self._extract_date(text),
            },
        )

    def _parse_items_fragment(self, fragment: str) -> list[dict[str, Any]]:
        item_pattern = re.compile(
            rf"\b(?P<qty>{QUANTITY_RE})\s+(?P<body>.*?)(?=(?:,?\s+and\s+|,\s*)\b(?:{QUANTITY_RE})\s+|$)",
            flags=re.IGNORECASE | re.DOTALL,
        )
        items = []
        for match in item_pattern.finditer(fragment):
            quantity = self._quantity_value(match.group("qty"))
            body = match.group("body").strip(" ,.-")
            if not body:
                continue
            spec = self._item_spec_from_body(body)
            spec["quantity"] = quantity
            items.append(spec)
        return items

    def _item_spec_from_body(self, body: str) -> dict[str, Any]:
        normalized = normalize_text(body)
        color = None
        size = None
        for alias, canonical in COLOR_ALIASES.items():
            if re.search(rf"\b{re.escape(alias)}\b", normalized):
                color = canonical
                break
        size_candidates = dict(SIZE_ALIASES)
        size_candidates.pop("m", None)
        size_candidates.pop("s", None)
        size_candidates.pop("l", None)
        for alias, canonical in size_candidates.items():
            if re.search(rf"\b{re.escape(alias)}\b", normalized):
                size = canonical
                break
        if size is None:
            for alias, canonical in {"s": "S", "m": "M", "l": "L"}.items():
                if re.search(rf"\b{alias}\b", normalized):
                    size = canonical
                    break
        return {"product_name": body, "color": color, "size": size}

    def _extract_customer(self, text: str) -> str | None:
        normalized = normalize_text(text)
        if "walk in" in normalized or "walkin" in normalized:
            return None
        for customer in self.store.customers.values():
            if normalize_text(customer.name) in normalized:
                return customer.name
        return None

    @staticmethod
    def _extract_payment(text: str) -> str:
        normalized = normalize_text(text)
        if "cash" in normalized:
            return "cash"
        if "card" in normalized:
            return "card"
        return "card"

    @staticmethod
    def _extract_date(text: str) -> str:
        dated_match = re.search(rf"dated\s+(today|{DATE_RE})", text, flags=re.IGNORECASE)
        if dated_match:
            return dated_match.group(1).lower()
        date_match = re.search(DATE_RE, text)
        if date_match:
            return date_match.group(0)
        return "today"

    @staticmethod
    def _extract_limit(normalized: str) -> int | None:
        digit_match = re.search(r"\b(?:top|first|best|show me the)?\s*(\d+)\s+(?:most\s+)?(?:profitable|profit|margin|products)", normalized)
        if digit_match:
            return int(digit_match.group(1))
        for word, value in NUMBER_WORDS.items():
            if re.search(rf"\b(?:top|first|best|show me the)?\s*{word}\s+(?:most\s+)?(?:profitable|profit|margin|products)", normalized):
                return value
        return None

    @staticmethod
    def _quantity_value(value: str) -> int:
        return FallbackPlanner._numeric_phrase_value(value)

    @staticmethod
    def _numeric_phrase_value(value: str) -> int:
        normalized = normalize_text(value).replace(" ", "-")
        if normalized.isdigit():
            return int(normalized)
        if normalized in NUMBER_WORDS:
            return NUMBER_WORDS[normalized]
        spaced = normalized.replace("-", " ")
        if spaced in NUMBER_WORDS:
            return NUMBER_WORDS[spaced]
        return NUMBER_WORDS[normalized]

    @staticmethod
    def _text_from_phrase(text: str, phrase: str) -> str | None:
        match = re.search(rf"\b{re.escape(phrase)}\b(?P<rest>.*)$", text, flags=re.IGNORECASE | re.DOTALL)
        return match.group(0).strip() if match else None

    @staticmethod
    def _looks_like_receive(normalized: str) -> bool:
        return "purchase order" in normalized and any(word in normalized for word in ["arrived", "received", "came in"])

    @staticmethod
    def _looks_like_return(normalized: str) -> bool:
        return any(word in normalized for word in ["return", "returning", "refund"])

    @staticmethod
    def _looks_like_profit_report(normalized: str) -> bool:
        report_words = ["top", "rank", "show", "what", "which", "most", "best"]
        profit_words = ["margin", "profit", "profitable", "profitability"]
        return any(word in normalized for word in report_words) and any(word in normalized for word in profit_words)

    @staticmethod
    def _looks_like_stockout_report(normalized: str) -> bool:
        stockout_phrases = [
            "stock out",
            "stockout",
            "stocking out",
            "running out",
            "about to stock",
            "inventory at risk",
            "at risk of stock",
            "at risk of stocking",
            "stock out risk",
            "stockout risk",
        ]
        return any(phrase in normalized for phrase in stockout_phrases)
