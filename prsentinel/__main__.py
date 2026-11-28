"""CLI: python -m prsentinel review --mock --fixture fixtures/pr-042
python -m prsentinel review --repo OWNER/REPO --pr 1
python -m prsentinel status
python -m prsentinel serve [--port 8765]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_budgets():
    from .guardrails import Budgets

    return Budgets(
        max_steps=int(os.environ.get("PRSENTINEL_MAX_STEPS", "12")),
        max_cost_usd=float(os.environ.get("PRSENTINEL_MAX_COST_USD", "0.50")),
        max_minutes=float(os.environ.get("PRSENTINEL_MAX_MINUTES", "10")),
        max_fix_lines=int(os.environ.get("PRSENTINEL_MAX_FIX_LINES", "50")),
    )


def cmd_review(args) -> int:
    from .agent import Agent
    from .github_io import fetch_pr

    agent = Agent(ROOT, mock=args.mock, budgets=_load_budgets())
    if args.mock:
        if not args.fixture:
            print("--mock needs --fixture <dir>", file=sys.stderr)
            return 2
        result = agent.review_fixture(Path(args.fixture))
    else:
        if not args.repo or args.pr is None:
            print("real mode needs --repo OWNER/REPO --pr N", file=sys.stderr)
            return 2
        pr = fetch_pr(args.repo, args.pr)
        result = agent.review_real_pr(pr)

    print(f"run:   {result.run_id}")
    print(f"PR:    {result.pr_title}")
    print(f"tests: {'PASS' if result.tests_passed else 'FAIL'} — {result.test_summary}")
    for f in result.findings:
        print(f"  [{f.level.upper()}] {f.path}: {f.reason}")
    for c in result.comments:
        print(f"  comment on {c['path']}: {c['body'][:120]}")
    for fx in result.fixes_applied:
        print(f"  fix applied: {fx['path']} ({fx['kind']}: {fx['old']} -> {fx['new']})")
    for fx in result.fixes_blocked:
        print(f"  fix BLOCKED: {fx['path']} — {fx['reason']}")
    print(f"summary: {result.summary}")
    print(f"trace: {result.trace_path}")
    return 0


def cmd_status(_args) -> int:
    runs_dir = ROOT / "runs"
    files = sorted(runs_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
    if not files:
        print(
            "no runs yet — try: python -m prsentinel review --mock --fixture fixtures/pr-042"
        )
        return 0
    latest = files[-1]
    lines = [
        json.loads(ln)
        for ln in latest.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    print(f"latest run: {latest.name} ({len(lines)} events)")
    for rec in lines[-12:]:
        print(f"  {rec['ts']} {rec['step']}/{rec['event']}")
    return 0


def cmd_serve(args) -> int:
    from .agent import Agent
    from .killswitch import KillSwitch, KillSwitchServer

    ks = KillSwitch(ROOT)
    ks.arm_signal_handler()
    agent = Agent(ROOT, mock=True, budgets=_load_budgets())
    server = KillSwitchServer(ks, agent.status, port=args.port)
    print(f"monitor on http://127.0.0.1:{args.port}/status — POST /kill to stop a run")
    server.serve_forever()
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="prsentinel")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_review = sub.add_parser("review")
    p_review.add_argument("--mock", action="store_true")
    p_review.add_argument("--fixture")
    p_review.add_argument("--repo")
    p_review.add_argument("--pr", type=int)
    p_review.set_defaults(func=cmd_review)
    p_status = sub.add_parser("status")
    p_status.set_defaults(func=cmd_status)
    p_serve = sub.add_parser("serve")
    p_serve.add_argument(
        "--port", type=int, default=int(os.environ.get("PRSENTINEL_PORT", "8765"))
    )
    p_serve.set_defaults(func=cmd_serve)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
