"""Checkout a PR's head branch into a scratch worktree (real-PR mode, H3).

Read-only clone of the public repo over HTTPS; pushes authenticate
through the `gh` credential helper (`gh auth setup-git`), so no token
is ever stored in this repo or printed in logs.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

COMMIT_AUTHOR_NAME = "PR Sentinel"
COMMIT_AUTHOR_EMAIL = "pr-sentinel@users.noreply.github.com"


def _git(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd) if cwd else None,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )


def clone_pr_branch(repo: str, head_branch: str, dest: Path) -> Path:
    """Clone `repo` at `head_branch` into `dest`. Raises on failure."""
    dest = Path(dest)
    proc = _git(
        "clone",
        "--depth",
        "50",
        "--branch",
        head_branch,
        "--single-branch",
        f"https://github.com/{repo}.git",
        str(dest),
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git clone failed: {(proc.stderr or proc.stdout).strip()}")
    return dest


def commit_and_push(
    worktree: Path, *, branch: str, message: str, paths: list[str]
) -> str:
    """Commit `paths` in `worktree` and push to `branch`.

    Returns the new commit sha. Raises if there is nothing to commit
    or the push fails. The caller must already have verified that a
    push is wanted (guardrails passed, fix still needed).
    """
    worktree = Path(worktree)
    proc = _git("add", "--", *paths, cwd=worktree)
    if proc.returncode != 0:
        raise RuntimeError(f"git add failed: {proc.stderr.strip()}")
    proc = _git(
        "-c",
        f"user.name={COMMIT_AUTHOR_NAME}",
        "-c",
        f"user.email={COMMIT_AUTHOR_EMAIL}",
        "commit",
        "-m",
        message,
        cwd=worktree,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"git commit failed (nothing to commit?): {(proc.stderr or proc.stdout).strip()}"
        )
    proc = _git("rev-parse", "HEAD", cwd=worktree)
    sha = proc.stdout.strip()
    proc = _git("push", "origin", branch, cwd=worktree)
    if proc.returncode != 0:
        raise RuntimeError(f"git push failed: {(proc.stderr or proc.stdout).strip()}")
    return sha
