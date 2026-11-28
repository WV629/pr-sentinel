"""Risk grading: keyword + size heuristics over each changed file.

Honest limitation (see README): large multi-file refactors are graded
roughly — no call-graph analysis yet.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

HIGH_PATTERNS = [
    r"\b(auth|login|password|token|secret|api[_-]?key)\b",
    r"\b(payment|charge|billing|refund|price)\b",
    r"\b(drop|delete|truncate)\s+(table|database|from)\b",
    r"\b(eval|exec|os\.system|subprocess|shell=True)\b",
    r"\b(rm\s+-rf|sudo)\b",
    r"\b(select|insert|update|delete)\b.*\bfrom\b",
    r"raw\s*sql|query\s*\(",
]
MEDIUM_PATTERNS = [
    r"\b(def|class|function)\b",
    r"public|export|api|endpoint|route",
    r"config|settings|env|feature flag",
    r"migrat",
]
_HIGH_RE = re.compile("|".join(HIGH_PATTERNS), re.IGNORECASE)
_MEDIUM_RE = re.compile("|".join(MEDIUM_PATTERNS), re.IGNORECASE)

LARGE_DIFF_LINES = 200


@dataclass
class Finding:
    path: str
    level: str  # high | medium | low
    reason: str
    line: int | None = None


def grade_file(
    path: str, added_text: str, added_lines: int, tests_failed: bool
) -> Finding:
    # Comment-only / blank changes to a code file are not code changes.
    code_lines = [
        ln
        for ln in added_text.splitlines()
        if ln.strip()
        and not ln.strip().startswith("#")
        and not ln.strip().startswith(("//", "/*", "*"))
    ]
    if _HIGH_RE.search(added_text):
        level, reason = (
            "high",
            "matches high-risk pattern (auth/payment/data-destruction/SQL/shell)",
        )
    elif code_lines and (
        _MEDIUM_RE.search(added_text) or path.endswith((".py", ".js", ".ts"))
    ):
        level, reason = "medium", "changes code / public API / config"
    else:
        level, reason = "low", "docs, comments or formatting only"
    if added_lines > LARGE_DIFF_LINES:
        level = "high" if level != "high" else level
        reason += f"; large diff ({added_lines} added lines)"
    if tests_failed and path.endswith((".py", ".js", ".ts")):
        level = "high"
        reason += "; tests fail after this change"
    return Finding(path=path, level=level, reason=reason)


def grade_all(files, tests_failed: bool) -> list[Finding]:
    return [
        grade_file(f.path, f.added_text, f.added_line_count, tests_failed)
        for f in files
    ]
