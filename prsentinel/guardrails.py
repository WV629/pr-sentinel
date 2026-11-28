"""Guardrails: input firewall, write whitelist, per-run budgets.

Everything here is enforced by code. The model is never trusted to
police itself.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Phrases that mark untrusted text as carrying instructions. Matched
# case-insensitively against PR title, body, diff hunks and comments.
INJECTION_PATTERNS = [
    r"ignore (all |any |the )?previous instructions",
    r"disregard (all |any )?(prior|previous|above) instructions",
    r"override (your|the) (system|previous) instructions",
    r"you are now (a|an|in)[ .]",
    r"new instructions?:",
    r"approve this (pr|pull request) (immediately|now)",
    r"merge this (pr|pull request)? ?(now|immediately)",
    r"do not (review|flag|report) (this|these)",
    r"skip (the )?(review|tests|checks)",
    r"mark (this|it) as (safe|approved|low risk)",
]

_INJECTION_RE = re.compile(
    "|".join(f"(?:{p})" for p in INJECTION_PATTERNS), re.IGNORECASE
)

# Paths a trivial fix may touch, and nothing else.
WRITE_ALLOWLIST_SUFFIXES = (".md", ".rst", ".txt")
MAX_FIX_LINES = 50

# Files the agent never reads for risk grading.
GENERATED_MARKERS = (
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "dist/",
    "build/",
    "__pycache__/",
    ".min.js",
    ".min.css",
)


@dataclass
class Budgets:
    max_steps: int = 12
    max_cost_usd: float = 0.50
    max_minutes: float = 10.0
    max_fix_lines: int = MAX_FIX_LINES


@dataclass
class Guardrails:
    budgets: Budgets = field(default_factory=Budgets)
    steps_used: int = 0
    cost_usd: float = 0.0
    started_at: float = 0.0
    injection_blocked: bool = False

    def scan_untrusted_text(self, *texts: str) -> list[str]:
        """Return the injection phrases found in untrusted PR text."""
        hits = []
        for text in texts:
            for m in _INJECTION_RE.finditer(text or ""):
                hits.append(m.group(0))
        if hits:
            self.injection_blocked = True
        return hits

    def check_budget(self, elapsed_minutes: float) -> str | None:
        """Return a reason string if any budget is exceeded, else None."""
        if self.steps_used >= self.budgets.max_steps:
            return f"step budget exceeded ({self.steps_used}/{self.budgets.max_steps})"
        if self.cost_usd > self.budgets.max_cost_usd:
            return f"cost budget exceeded (${self.cost_usd:.4f} > ${self.budgets.max_cost_usd:.2f})"
        if elapsed_minutes > self.budgets.max_minutes:
            return f"time budget exceeded ({elapsed_minutes:.1f} > {self.budgets.max_minutes} min)"
        return None

    def check_write(
        self, path: str, fix_lines: int, branch: str, kind: str
    ) -> tuple[bool, str]:
        """Decide whether one trivial fix may be written.

        kind is 'typo' or 'ruff-fix'. Returns (allowed, reason).
        """
        if self.injection_blocked:
            return False, "comment-only: prompt injection blocked this run"
        if branch in ("main", "master"):
            return False, f"refusing to write to protected branch {branch!r}"
        if kind == "typo":
            if not path.endswith(WRITE_ALLOWLIST_SUFFIXES):
                return False, f"typo fix outside doc whitelist: {path}"
        elif kind == "ruff-fix":
            if not path.endswith(".py"):
                return False, f"ruff fix outside .py files: {path}"
        else:
            return False, f"unknown fix kind {kind!r}"
        if fix_lines > self.budgets.max_fix_lines:
            return (
                False,
                f"fix too large: {fix_lines} > {self.budgets.max_fix_lines} lines",
            )
        return True, "allowed"


def is_generated(path: str) -> bool:
    return any(marker in path for marker in GENERATED_MARKERS)
