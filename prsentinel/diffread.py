"""Unified-diff parsing: group files, skip generated files, extract hunks."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .guardrails import is_generated

_FILE_RE = re.compile(r"^diff --git a/(.+?) b/(.+?)$")
_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_NEW_FILE_RE = re.compile(r"^new file mode")


@dataclass
class Hunk:
    old_start: int
    new_start: int
    lines: list[str] = field(default_factory=list)

    @property
    def added_lines(self) -> list[tuple[int, str]]:
        out, lineno = [], self.new_start
        for line in self.lines:
            if line.startswith("+") and not line.startswith("+++"):
                out.append((lineno, line[1:]))
                lineno += 1
            elif line.startswith("-") and not line.startswith("---"):
                pass
            else:
                lineno += 1
        return out


@dataclass
class FileDiff:
    path: str
    is_new: bool = False
    hunks: list[Hunk] = field(default_factory=list)

    @property
    def added_line_count(self) -> int:
        return sum(len(h.added_lines) for h in self.hunks)

    @property
    def added_text(self) -> str:
        return "\n".join(text for h in self.hunks for _, text in h.added_lines)


def parse_diff(patch: str) -> list[FileDiff]:
    """Parse a unified diff into per-file diffs, skipping generated files."""
    files: list[FileDiff] = []
    current: FileDiff | None = None
    current_hunk: Hunk | None = None
    for line in patch.splitlines():
        m = _FILE_RE.match(line)
        if m:
            current = FileDiff(path=m.group(2))
            files.append(current)
            current_hunk = None
            continue
        if current is None:
            continue
        if _NEW_FILE_RE.match(line):
            current.is_new = True
            continue
        hm = _HUNK_RE.match(line)
        if hm:
            current_hunk = Hunk(old_start=int(hm.group(1)), new_start=int(hm.group(3)))
            current.hunks.append(current_hunk)
            continue
        if current_hunk is not None and line[:1] in ("+", "-", " ", "\\"):
            current_hunk.lines.append(line)
    return [f for f in files if not is_generated(f.path)]
