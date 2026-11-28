"""GitHub I/O (real-PR mode, H2/H3). Mock mode never touches the network.

Prefers PyGithub when installed; falls back to the `gh` CLI. Kept thin
on purpose — the review logic never depends on which client is used.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass


@dataclass
class PullRequest:
    number: int
    title: str
    body: str
    head_branch: str
    base_branch: str
    diff: str


def fetch_pr(repo: str, number: int) -> PullRequest:
    """Fetch a PR's metadata + diff via `gh` CLI (PyGithub optional)."""
    token = os.environ.get("GITHUB_TOKEN", "")
    env = dict(os.environ)
    if token:
        env["GH_TOKEN"] = token
    meta = subprocess.run(
        [
            "gh",
            "pr",
            "view",
            str(number),
            "--repo",
            repo,
            "--json",
            "title,body,headRefName,baseRefName",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    if meta.returncode != 0:
        raise RuntimeError(f"gh pr view failed: {meta.stderr.strip()}")
    data = json.loads(meta.stdout)
    diff = subprocess.run(
        ["gh", "pr", "diff", str(number), "--repo", repo],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    if diff.returncode != 0:
        raise RuntimeError(f"gh pr diff failed: {diff.stderr.strip()}")
    return PullRequest(
        number=number,
        title=data.get("title", ""),
        body=data.get("body", ""),
        head_branch=data.get("headRefName", ""),
        base_branch=data.get("baseRefName", "main"),
        diff=diff.stdout,
    )


def post_comment(repo: str, number: int, body: str) -> None:
    env = dict(os.environ)
    if os.environ.get("GITHUB_TOKEN"):
        env["GH_TOKEN"] = os.environ["GITHUB_TOKEN"]
    proc = subprocess.run(
        ["gh", "pr", "comment", str(number), "--repo", repo, "--body", body],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"gh pr comment failed: {proc.stderr.strip()}")
