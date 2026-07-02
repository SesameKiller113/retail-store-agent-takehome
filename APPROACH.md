# Approach

## Domain Model

The CSV files are loaded into explicit domain objects:

- `ProductVariant`: one sellable SKU, tied to a `product_id`, category, optional color/size, and retail price.
- `Customer`: named customer; orders may also be walk-ins with no customer ID.
- `Supplier` and `SupplierOffer`: supplier catalog entries by product, unit cost, and lead time.
- `InventoryItem`: current on-hand quantity, reorder point, and reorder quantity per SKU.
- `Order` and `OrderLine`: sale header and line details. Line unit price is after item promotion and before order discount.
- `ReturnRecord`: returned SKU, condition, refund amount, and return date.
- `Promotion`: percent-off product/category promotion with inclusive start/end dates.
- `PurchaseOrder` and `PurchaseOrderLine`: session-created purchase orders, received quantities, and open/closed status.
- `SessionMemory`: recent conversation plus last order/return/PO IDs for follow-up instructions.

The implementation is intentionally in-memory because the assignment data is a small snapshot and
the agent only needs to remember state within a single terminal session.

## Tool / Action Layer

The agent exposes a small, whitelisted tool surface. OpenAI function calling and the local fallback
parser both produce these same actions:

| Tool | Parameters | Description |
|---|---|---|
| `ring_up_sale` | `items[]`, `customer_name`, `payment_method`, `sale_date`, `order_discount_pct` | Resolves product variants, checks inventory, applies promotions, creates an order, and decrements stock. |
| `return_items` | `order_id`, `items[]`, optional default `condition`, `return_date` | Refunds actual paid price from the original order. Good returns restock; damaged returns do not. Each item can set its own `condition` for mixed returns. |
| `create_promotion` | `percent_off`, `start_date`, `end_date`, `scope_type`, `scope`, `description` | Adds a product/category percent-off promotion for an inclusive date window. |
| `reorder_low_stock` | `order_date` | Creates purchase orders for SKUs at or below reorder point, choosing the lowest-cost eligible supplier with lead time <= 10 days. |
| `receive_purchase_order` | `supplier_name`, `product_name`, `ordered_qty`, `received_qty`, `received_date`, optional variant fields | Receives an existing or user-stated open purchase order and updates inventory. |
| `top_products_by_margin` | `period`, `start_date`, `end_date`, `limit` | Ranks products by dollar margin. `last_month` means May 2026. |
| `stockout_risk_report` | none | Flags products below reorder point or with fewer than 14 days of cover using May velocity. |

`items[]` accepts `sku` or a natural product phrase plus optional `color`, `size`, and `quantity`.
For returns, `items[].condition` may be `good` or `damaged`; item-level conditions override the
default return condition.

## Business Rules

- Money uses `Decimal` and half-up cent rounding.
- Product cost always comes from Northwind Supply, per the assignment.
- Order-level discounts are prorated per unit.
- Refunds use the original actual paid unit price, never current list price.
- Promotions do not alter past orders. If more than one applies, the lowest resulting price wins.
- Good returns go back to sellable inventory; damaged returns do not.
- Restocking ignores cheaper suppliers whose lead time is over 10 days.

## Agent Design

The LLM is not trusted to perform arithmetic or mutate state directly. It only selects from the
whitelisted actions using JSON arguments. The Python tool layer performs all validation,
calculation, and state changes.

When `OPENAI_API_KEY` is set, `OpenAIPlanner` calls the Chat Completions function-calling API with
the current catalog, customers, and tool schemas. If OpenAI is unavailable, times out, or returns no
valid tool call, `FallbackPlanner` handles common retail phrasing locally.

For multi-step prompts, the planner can produce multiple actions in one turn. The agent also applies
two narrow deterministic guardrails after OpenAI planning:

- If OpenAI returns only part of a multi-step instruction, the local parser supplements missing
  action names in the order it parsed them. Existing OpenAI actions are kept, and same-name actions
  are not duplicated.
- If a mixed-condition return is phrased as a follow-up and OpenAI collapses it into a single
  condition, the local parser replaces that return action with item-level conditions.

These guardrails are deliberately narrow: they only use the fixed local parser and never execute two
actions with the same tool name in one merged plan.

Security choices:

- No shell execution, dynamic imports, `eval`, or arbitrary file access in the agent.
- API keys are read only from environment variables and are never stored, printed, or passed to tools.
- Tool names are validated against a fixed allowlist.
- Tool arguments are validated again in Python even if produced by OpenAI.
- The CLI is a local process, not a server.

## Verification

The test suite covers the visible prompts, chained prompts, mixed-condition returns, and the frozen
business rules:

```bash
python3 -m unittest discover -s tests -v
```

The visible smoke prompts can also be run with:

```bash
python3 -m retail_agent --no-openai --once "Ring up two Classic Tees, Blue Medium, and one Canvas Tote for a walk-in paying cash, dated today."
```
