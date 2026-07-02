# Retail Store Agent

This is a command-line AI agent for the retail store take-home. It loads the seed CSV exports,
builds an in-memory domain model, exposes deterministic store tools, and uses OpenAI function
calling when `OPENAI_API_KEY` is available. If no key is configured, it falls back to a local
parser that still covers the core workflows, visible prompts, and several natural-language
variants.

The implementation uses only the Python standard library.

## Run

```bash
python3 -m retail_agent
```

Optional OpenAI setup:

```bash
export OPENAI_API_KEY="..."
export OPENAI_MODEL="gpt-5.5"
python3 -m retail_agent
```

To verify that OpenAI is actually reachable and returning a tool call, run:

```bash
python3 -m retail_agent --check-openai
```

The normal CLI falls back to the local parser if OpenAI is unavailable. If you want OpenAI failures
to be visible while testing, use:

```bash
python3 -m retail_agent --require-openai
```

Useful local-only smoke test:

```bash
python3 -m retail_agent --no-openai --once "What's about to stock out?"
```

Exit interactive mode with `exit` or Ctrl-D.

## Test

```bash
python3 -m unittest discover -s tests -v
```

## Submission Map

- Domain model and schema: [APPROACH.md](APPROACH.md#domain-model)
- Tool/action layer names, parameters, and descriptions: [APPROACH.md](APPROACH.md#tool--action-layer)
- Approach writeup and safety notes: [APPROACH.md](APPROACH.md#agent-design)
- Runnable CLI entrypoint: `python3 -m retail_agent`

## What It Supports

- Ring up sales for walk-ins or known customers, with inventory checks.
- Apply active product/category promotions by inclusive date window.
- Process good, damaged, or mixed-condition returns against original orders using the actual paid price.
- Reorder SKUs at or below reorder point from the lowest-cost supplier that can deliver in 10 days.
- Receive full or partial purchase orders into inventory.
- Report top products by May 2026 dollar margin.
- Report products about to stock out using reorder points and May sales velocity.
- Remember session context for follow-ups like `now refund that`.
- Handle multi-step instructions such as creating a promotion, ringing up a sale, then running a report.

## Example Prompts

```text
Ring up two Classic Tees, Blue Medium, and one Canvas Tote for a walk-in paying cash, dated today.
```

```text
Put all hoodies on 20% off from 2026-06-20 to 2026-06-22, then ring up one Gray Medium hoodie dated 2026-06-21 and tell me the price.
```

```text
now refund that, but the tote is damaged and the mug is good
```

See [APPROACH.md](APPROACH.md) for the schema, tool/action layer, and design notes.
