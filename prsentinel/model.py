"""Model interface: deterministic mock stub + DeepSeek (OpenAI-compatible).

The mock model is rule-based and reproducible — it never surprises you.
The real model only ever returns structured JSON decisions; tool calls and
all writes are executed by Python code, never by model-generated shell.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from dataclasses import dataclass, field

TYPO_MAP = {
    "recieve": "receive",
    "seperate": "separate",
    "occured": "occurred",
    "teh": "the",
    "adress": "address",
    "enviroment": "environment",
}


@dataclass
class Decision:
    comments: list[dict] = field(default_factory=list)  # {path, line, body}
    fixes: list[dict] = field(default_factory=list)  # {path, kind, old, new}
    summary: str = ""


class MockModel:
    """Deterministic stub: decisions derived from rules, not an LLM."""

    def decide(self, *, findings, test_result, files) -> Decision:
        comments, fixes = [], []
        for finding in findings:
            if finding.level == "high":
                comments.append(
                    {
                        "path": finding.path,
                        "line": None,
                        "body": f"High risk: {finding.reason}. Please add tests or split this change.",
                    }
                )
            elif finding.level == "medium":
                comments.append(
                    {
                        "path": finding.path,
                        "line": None,
                        "body": f"Medium risk: {finding.reason}.",
                    }
                )
        if not test_result.passed:
            for failure in test_result.failures:
                comments.append(
                    {
                        "path": "tests",
                        "line": None,
                        "body": f"Tests failing after this PR: {failure} — {test_result.summary}",
                    }
                )
        for f in files:
            for hunk in f.hunks:
                for lineno, text in hunk.added_lines:
                    for wrong, right in TYPO_MAP.items():
                        if re.search(rf"\b{wrong}\b", text, re.IGNORECASE):
                            fixes.append(
                                {
                                    "path": f.path,
                                    "kind": "typo",
                                    "old": wrong,
                                    "new": right,
                                    "line": lineno,
                                }
                            )
        high = sum(1 for x in findings if x.level == "high")
        summary = (
            f"Reviewed {len(files)} file(s): {high} high-risk, "
            f"{sum(1 for x in findings if x.level == 'medium')} medium-risk. "
            f"Tests: {'passing' if test_result.passed else 'FAILING'} "
            f"({test_result.summary}). {len(fixes)} trivial fix(es) proposed."
        )
        return Decision(comments=comments, fixes=fixes, summary=summary)


class DeepSeekModel:
    """DeepSeek Chat via OpenAI-compatible /chat/completions (urllib only)."""

    def __init__(self) -> None:
        self.api_key = os.environ.get("DEEPSEEK_API_KEY", "")
        self.base_url = os.environ.get(
            "PRSENTINEL_MODEL_BASE_URL", "https://api.deepseek.com"
        )
        self.model = os.environ.get("PRSENTINEL_MODEL_NAME", "deepseek-chat")
        if not self.api_key:
            raise RuntimeError("DEEPSEEK_API_KEY is not set")

    def decide(self, *, findings, test_result, files) -> Decision:
        prompt = (
            "You review a pull request. Reply with JSON only: "
            '{"comments": [{"path": str, "line": int|null, "body": str}], '
            '"fixes": [{"path": str, "kind": "typo", "old": str, "new": str}], '
            '"summary": str}. Only propose typo fixes. Findings:\n'
            + json.dumps([f.__dict__ for f in findings], ensure_ascii=False)
            + f"\nTests passed={test_result.passed}: {test_result.summary}"
        )
        req = urllib.request.Request(
            f"{self.base_url.rstrip('/')}/chat/completions",
            data=json.dumps(
                {
                    "model": self.model,
                    "messages": [{"role": "user", "content": prompt}],
                    "response_format": {"type": "json_object"},
                }
            ).encode(),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            payload = json.loads(resp.read())
        raw = payload["choices"][0]["message"]["content"]
        data = json.loads(raw)
        return Decision(
            comments=data.get("comments", []),
            fixes=data.get("fixes", []),
            summary=data.get("summary", ""),
        )


def load_model(mock: bool):
    return MockModel() if mock else DeepSeekModel()
