"""Real-PR run orchestration (H3): fetch -> checkout -> review -> fix -> push -> comment.

Idempotency (plan H3): a PR is only processed once per head sha.
- Before posting, live PR comments are checked for the review marker
  carrying this head sha — a re-run never double-posts.
- Before pushing, each fix is re-checked against the checked-out file:
  if the typo is already gone, the fix is skipped, not re-pushed.
- A local state file (runs/state.json, gitignored) records finished
  runs so `poll` skips PRs it already handled.

Nothing here trusts the model: fixes only reach the PR branch after
the code guardrails in guardrails.py already allowed them, and only
trivial kinds (typo / ruff-fix) are ever applied.
"""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

from .agent import Agent
from .checkout import clone_pr_branch, commit_and_push
from .github_io import fetch_pr, list_comment_bodies, list_open_prs, pr_head_sha

MARKER = "<!-- pr-sentinel:review -->"
COMMIT_PREFIX = "pr-sentinel: apply trivial fixes"


def state_path(root: Path) -> Path:
    return Path(root) / "runs" / "state.json"


def load_state(root: Path) -> dict:
    path = state_path(root)
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def save_state(root: Path, state: dict) -> None:
    path = state_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def state_key(repo: str, number: int, head_sha: str) -> str:
    return f"{repo}#{number}@{head_sha}"


def already_commented(bodies: list[str], head_sha: str) -> bool:
    """True if a PR Sentinel review comment for this head sha exists."""
    return any(MARKER in body and head_sha in body for body in bodies)


def apply_typo_fix(worktree: Path, fix: dict) -> bool:
    """Apply one typo fix to the checked-out tree. Returns True if changed.

    Case-preserving: 'enviroment' -> 'environment', 'Recieve' ->
    'Receive'. Returns False when the typo is no longer there (already
    applied by an earlier run, or the line drifted) — the caller then
    skips the push for that fix instead of failing.
    """
    path = Path(worktree) / fix["path"]
    if not path.exists():
        return False
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    old, new = fix["old"], fix["new"]
    lineno = fix.get("line")

    def _replace(line: str) -> str | None:
        if old in line:
            return line.replace(old, new, 1)
        cap_old, cap_new = old.capitalize(), new.capitalize()
        if cap_old in line:
            return line.replace(cap_old, cap_new, 1)
        return None

    candidates = []
    if isinstance(lineno, int) and 1 <= lineno <= len(lines):
        candidates.append(lineno - 1)
    candidates.extend(i for i in range(len(lines)) if i not in candidates)
    for idx in candidates:
        replaced = _replace(lines[idx])
        if replaced is not None and replaced != lines[idx]:
            lines[idx] = replaced
            path.write_text("".join(lines), encoding="utf-8")
            return True
    return False


def compose_comment(*, pr_number: int, head_sha: str, run_id: str, result) -> str:
    lines = [
        MARKER,
        f"## PR Sentinel review — run `{run_id}`",
        "",
        f"Head: `{head_sha}`",
        f"Tests: **{'PASS' if result.tests_passed else 'FAIL'}** — {result.test_summary}",
        "",
        "### Findings",
    ]
    if result.findings:
        for f in result.findings:
            lines.append(f"- [{f.level.upper()}] `{f.path}`: {f.reason}")
    else:
        lines.append("- No findings.")
    lines.append("")
    lines.append("### Fixes")
    if result.fixes_applied:
        for fx in result.fixes_applied:
            lines.append(
                f"- Applied: `{fx['path']}` ({fx['kind']}: {fx['old']} → {fx['new']})"
            )
    if result.fixes_blocked:
        for fx in result.fixes_blocked:
            lines.append(
                f"- Blocked: `{fx['path']}` — {fx['reason']}"
            )
    if not result.fixes_applied and not result.fixes_blocked:
        lines.append("- None proposed.")
    lines.append("")
    lines.append("### Summary")
    lines.append(result.summary or "(no summary)")
    lines.append("")
    lines.append(
        "_Reviewed by PR Sentinel (mock model — deterministic, no API key). "
        "Full JSONL trace is kept in the agent repo, not here._"
    )
    return "\n".join(lines)


def run_real_pr(
    repo: str,
    number: int,
    *,
    mock: bool,
    budgets,
    root: Path,
    dry_run: bool = False,
) -> dict:
    """Run the full unattended loop on one real PR. Returns an outcome dict."""
    root = Path(root)
    pr = fetch_pr(repo, number)
    head_sha = pr_head_sha(repo, number)
    key = state_key(repo, number, head_sha)
    state = load_state(root)
    if state.get(key, {}).get("done"):
        return {
            "pr": number,
            "head_sha": head_sha,
            "status": "already-processed",
            "run_id": state[key].get("run_id", ""),
        }

    agent = Agent(root, mock=mock, budgets=budgets)
    outcome: dict = {
        "pr": number,
        "head_sha": head_sha,
        "status": "done",
        "run_id": agent.trace.run_id,
        "comment_posted": False,
        "fix_commit": None,
        "fixes_pushed": [],
        "fixes_skipped": [],
        "push_error": None,
    }
    with tempfile.TemporaryDirectory(prefix="prsentinel-pr-") as tmp:
        worktree = clone_pr_branch(repo, pr.head_branch, Path(tmp) / "repo")
        result = agent.review_real_pr(pr, target_dir=worktree)
        outcome["tests_passed"] = result.tests_passed
        outcome["findings"] = [
            {"path": f.path, "level": f.level, "reason": f.reason}
            for f in result.findings
        ]
        outcome["summary"] = result.summary

        # Apply guardrail-approved fixes to the checked-out branch.
        changed_paths: list[str] = []
        for fix in result.fixes_applied:
            if fix["kind"] == "typo":
                changed = apply_typo_fix(worktree, fix)
            else:
                changed = False  # unknown kind: never write blindly
            if changed:
                outcome["fixes_pushed"].append(fix)
                if fix["path"] not in changed_paths:
                    changed_paths.append(fix["path"])
            else:
                outcome["fixes_skipped"].append({**fix, "reason": "already applied or not found"})
            agent.trace.event(
                "apply_fixes",
                "fix_applied_to_tree" if changed else "fix_skipped_on_tree",
                **{k: fix[k] for k in ("path", "kind", "old", "new") if k in fix},
            )
        if changed_paths and not dry_run:
            desc = "; ".join(
                f"{f['path']}: {f['old']} → {f['new']}" for f in outcome["fixes_pushed"]
            )
            try:
                outcome["fix_commit"] = commit_and_push(
                    worktree,
                    branch=pr.head_branch,
                    message=f"{COMMIT_PREFIX} ({desc})",
                    paths=changed_paths,
                )
            except RuntimeError as exc:
                outcome["push_error"] = str(exc)
                agent.trace.event("push", "push_failed", reason=str(exc))
        elif changed_paths and dry_run:
            outcome["fix_commit"] = "(dry-run: not pushed)"

        # Post the summary comment, once per head sha.
        bodies = list_comment_bodies(repo, number)
        if already_commented(bodies, head_sha):
            outcome["comment_posted"] = True
            outcome["comment_note"] = "already present for this head sha"
        elif not dry_run:
            from .github_io import post_comment

            body = compose_comment(
                pr_number=number,
                head_sha=head_sha,
                run_id=agent.trace.run_id,
                result=result,
            )
            if outcome["push_error"]:
                body += f"\n\n> Fix push failed: {outcome['push_error']}"
            post_comment(repo, number, body)
            outcome["comment_posted"] = True
            agent.trace.event("comment", "posted", pr=number)
        else:
            outcome["comment_note"] = "dry-run: not posted"

    if dry_run:
        # Dry runs never mark a PR done: the real run must still happen.
        return outcome
    done = outcome["push_error"] is None
    state[key] = {
        "run_id": outcome["run_id"],
        "done": done,
        "comment_posted": outcome["comment_posted"],
        "fix_commit": outcome["fix_commit"],
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    save_state(root, state)
    return outcome


def poll_repo(
    repo: str, *, mock: bool, budgets, root: Path, dry_run: bool = False
) -> list[dict]:
    """Run the loop on every open PR in `repo` that is not done yet."""
    outcomes = []
    for pr in list_open_prs(repo):
        try:
            outcomes.append(
                run_real_pr(
                    repo,
                    pr["number"],
                    mock=mock,
                    budgets=budgets,
                    root=root,
                    dry_run=dry_run,
                )
            )
        except Exception as exc:  # noqa: BLE001 — one PR must not kill the poll
            outcomes.append(
                {"pr": pr["number"], "status": "error", "error": str(exc)}
            )
    return outcomes
