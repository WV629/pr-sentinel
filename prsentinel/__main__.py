"""CLI: python -m prsentinel review --mock --fixture fixtures/pr-042
python -m prsentinel review --mock --repo OWNER/REPO --pr 1
python -m prsentinel review --repo OWNER/REPO --pr 1
python -m prsentinel poll --mock --repo OWNER/REPO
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

    if args.fixture:
        # Fixture mode: mock model against a local fixture dir.
        agent = Agent(ROOT, mock=True, budgets=_load_budgets())
        result = agent.review_fixture(Path(args.fixture))
        _print_result(result)
        return 0
    if args.repo and args.pr is not None:
        # Real mode: checkout the PR branch, review, push trivial fixes,
        # post one summary comment. --mock selects the deterministic
        # stub model (no API key); without it, DeepSeek is used.
        from .runner import run_real_pr

        outcome = run_real_pr(
            args.repo,
            args.pr,
            mock=args.mock,
            budgets=_load_budgets(),
            root=ROOT,
            dry_run=args.dry_run,
        )
        print(f"PR #{outcome['pr']} head {outcome.get('head_sha', '')[:7]}: {outcome['status']}")
        if outcome["status"] != "already-processed":
            print(f"run:   {outcome['run_id']}")
            print(f"tests: {'PASS' if outcome.get('tests_passed') else 'FAIL'}")
            for f in outcome.get("findings", []):
                print(f"  [{f['level'].upper()}] {f['path']}: {f['reason']}")
            print(f"fixes pushed: {len(outcome.get('fixes_pushed', []))}"
                  + (f" (commit {outcome['fix_commit'][:7]})" if outcome.get("fix_commit") and isinstance(outcome["fix_commit"], str) and len(outcome["fix_commit"]) >= 7 else ""))
            print(f"fixes skipped: {len(outcome.get('fixes_skipped', []))}")
            if outcome.get("push_error"):
                print(f"push error: {outcome['push_error']}")
            print(f"comment posted: {outcome['comment_posted']}"
                  + (f" ({outcome['comment_note']})" if outcome.get("comment_note") else ""))
            print(f"summary: {outcome.get('summary', '')}")
        return 0
    print("review needs --fixture <dir> (mock) or --repo OWNER/REPO --pr N",
          file=sys.stderr)
    return 2


def _print_result(result) -> None:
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


def cmd_poll(args) -> int:
    from .runner import poll_repo

    outcomes = poll_repo(
        args.repo,
        mock=args.mock,
        budgets=_load_budgets(),
        root=ROOT,
        dry_run=args.dry_run,
    )
    for o in outcomes:
        extra = ""
        if o["status"] == "done":
            extra = (
                f" tests={'PASS' if o.get('tests_passed') else 'FAIL'}"
                f" fixes_pushed={len(o.get('fixes_pushed', []))}"
                f" comment={o.get('comment_posted')}"
            )
        elif o["status"] == "error":
            extra = f" error={o.get('error', '')}"
        print(f"PR #{o['pr']}: {o['status']}{extra}")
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
    p_review.add_argument("--dry-run", action="store_true",
                          help="run everything except pushing fixes / posting comments")
    p_review.set_defaults(func=cmd_review)
    p_poll = sub.add_parser("poll")
    p_poll.add_argument("--repo", required=True)
    p_poll.add_argument("--mock", action="store_true")
    p_poll.add_argument("--dry-run", action="store_true")
    p_poll.set_defaults(func=cmd_poll)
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
