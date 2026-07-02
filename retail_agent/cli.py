from __future__ import annotations

import argparse
import os
from pathlib import Path

from .agent import RetailAgent
from .errors import UserFacingError
from .planner import FallbackPlanner, OpenAIPlanner
from .store import RetailStore


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python3 -m retail_agent", description="Interactive retail store agent.")
    parser.add_argument("--data-dir", default="data", help="Directory containing the seed CSV files.")
    parser.add_argument("--once", help="Run one instruction and exit. Useful for smoke tests.")
    parser.add_argument("--no-openai", action="store_true", help="Disable OpenAI planning and use local parsing only.")
    parser.add_argument("--model", help="OpenAI model name. Defaults to OPENAI_MODEL or gpt-5.5.")
    parser.add_argument(
        "--require-openai",
        action="store_true",
        help="Fail instead of falling back to the local parser if OpenAI planning fails.",
    )
    parser.add_argument(
        "--check-openai",
        action="store_true",
        help="Check that OpenAI returns a retail tool call, then exit. This may incur a tiny API charge.",
    )
    return parser


def make_agent(args: argparse.Namespace) -> RetailAgent:
    data_dir = Path(args.data_dir)
    store = RetailStore.load(data_dir)
    if args.no_openai:
        planner = FallbackPlanner(store)
    else:
        planner = OpenAIPlanner(store, model=args.model, require_success=args.require_openai)
    return RetailAgent(store, planner=planner)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.check_openai:
        store = RetailStore.load(Path(args.data_dir))
        planner = OpenAIPlanner(store, model=args.model, require_success=True)
        try:
            actions = planner.plan("What's about to stock out?")
        except UserFacingError as exc:
            print(f"OpenAI planner check failed: {exc}")
            return 1
        names = ", ".join(action.name for action in actions)
        print(f"OpenAI planner check succeeded with model {planner.model}: {names}")
        return 0

    agent = make_agent(args)
    if args.once:
        print(agent.handle(args.once))
        return 0

    provider = "OpenAI tool calling" if os.getenv("OPENAI_API_KEY") and not args.no_openai else "local parser"
    print(f"Retail Store Agent ready ({provider}). Type 'exit' or Ctrl-D to quit.")
    while True:
        try:
            user_message = input("> ")
        except EOFError:
            print()
            return 0
        if user_message.strip().lower() in {"exit", "quit"}:
            return 0
        print(agent.handle(user_message))


if __name__ == "__main__":
    raise SystemExit(main())
