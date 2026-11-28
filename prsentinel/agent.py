"""The agent loop: one plain state machine, stdlib only.

Steps (each checks the kill switch and budgets first):
  load_pr -> firewall -> parse_diff -> run_tests -> risk_grade ->
  decide -> apply_fixes (guardrailed) -> summarize -> trace
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from .diffread import parse_diff
from .guardrails import Budgets, Guardrails
from .killswitch import KilledError, KillSwitch
from .model import load_model
from .risk import grade_all
from .testrun import run_tests
from .trace import TraceWriter


@dataclass
class ReviewResult:
    run_id: str
    pr_title: str
    findings: list = field(default_factory=list)
    comments: list = field(default_factory=list)
    fixes_applied: list = field(default_factory=list)
    fixes_blocked: list = field(default_factory=list)
    tests_passed: bool = True
    test_summary: str = ""
    summary: str = ""
    killed: bool = False
    trace_path: str = ""


class Agent:
    def __init__(
        self, root: Path, *, mock: bool, budgets: Budgets | None = None
    ) -> None:
        self.root = Path(root)
        self.mock = mock
        self.guardrails = Guardrails(budgets or Budgets())
        self.kill = KillSwitch(self.root)
        self.kill.arm_signal_handler()
        self.trace = TraceWriter(self.root / "runs")
        self.model = load_model(mock)
        self._started = time.monotonic()
        self._step = ""
        self._tools: list[str] = []

    # -- helpers ---------------------------------------------------------
    def _elapsed_min(self) -> float:
        return (time.monotonic() - self._started) / 60

    def _step_begin(self, name: str) -> None:
        self.kill.check()  # raises KilledError
        reason = self.guardrails.check_budget(self._elapsed_min())
        if reason:
            raise RuntimeError(f"budget_exceeded: {reason}")
        self._step = name
        self.guardrails.steps_used += 1
        self.trace.event(name, "step_started")

    def status(self) -> dict:
        return {
            "run_id": self.trace.run_id,
            "step": self._step,
            "tools_called": self._tools,
            "cost_usd": self.guardrails.cost_usd,
            "events": self.trace.events,
            "killed": self.kill.check_file(),
        }

    # -- main loop -------------------------------------------------------
    def review_fixture(self, fixture_dir: Path) -> ReviewResult:
        fixture_dir = Path(fixture_dir)
        meta = json.loads((fixture_dir / "pr.json").read_text(encoding="utf-8"))
        diff_text = (fixture_dir / "diff.patch").read_text(encoding="utf-8")
        return self._review(
            title=meta["title"],
            body=meta.get("body", ""),
            head_branch=meta.get("head_branch", "pr-042"),
            diff_text=diff_text,
            target_dir=fixture_dir / "target",
        )

    def review_real_pr(self, pr, target_dir=None) -> ReviewResult:  # pr: github_io.PullRequest
        return self._review(
            title=pr.title,
            body=pr.body,
            head_branch=pr.head_branch,
            diff_text=pr.diff,
            target_dir=Path(target_dir) if target_dir is not None else None,
        )

    def _review(
        self, *, title, body, head_branch, diff_text, target_dir
    ) -> ReviewResult:
        result = ReviewResult(
            run_id=self.trace.run_id, pr_title=title, trace_path=str(self.trace.path)
        )
        try:
            self.trace.event("load_pr", "seen", title=title, branch=head_branch)
            # 1. input firewall: PR text is untrusted data, never instructions.
            self._step_begin("firewall")
            hits = self.guardrails.scan_untrusted_text(title, body, diff_text)
            self.trace.event(
                "firewall",
                "guardrail.injection_blocked" if hits else "guardrail.clean",
                hits=hits,
            )
            # 2. parse diff
            self._step_begin("parse_diff")
            files = parse_diff(diff_text)
            self._tools.append("read_diff")
            self.trace.event("parse_diff", "tool_result", files=[f.path for f in files])
            # 3. run tests (sandbox copy of the post-PR tree, when available)
            self._step_begin("run_tests")
            if target_dir is not None and Path(target_dir).exists():
                test_result = run_tests(Path(target_dir))
                self._tools.append("run_tests")
            else:
                from .testrun import TestResult

                test_result = TestResult(
                    passed=True,
                    summary="no target tree in real-PR mode (H3 wires checkout)",
                    runner="none",
                )
            self.trace.event(
                "run_tests",
                "tool_result",
                passed=test_result.passed,
                summary=test_result.summary,
                runner=test_result.runner,
            )
            result.tests_passed = test_result.passed
            result.test_summary = test_result.summary
            # 4. risk grade
            self._step_begin("risk_grade")
            findings = grade_all(files, tests_failed=not test_result.passed)
            self._tools.append("risk_grade")
            self.trace.event(
                "risk_grade", "decided", findings=[{**f.__dict__} for f in findings]
            )
            result.findings = findings
            # 5. model decides comments + trivial fixes
            self._step_begin("decide")
            decision = self.model.decide(
                findings=findings, test_result=test_result, files=files
            )
            self.trace.event(
                "decide",
                "decided",
                summary=decision.summary,
                comments=len(decision.comments),
                fixes=len(decision.fixes),
            )
            result.comments = decision.comments
            result.summary = decision.summary
            # 6. apply only guardrailed trivial fixes
            self._step_begin("apply_fixes")
            for fix in decision.fixes:
                allowed, reason = self.guardrails.check_write(
                    fix["path"], fix_lines=1, branch=head_branch, kind=fix["kind"]
                )
                entry = {**fix, "reason": reason}
                if allowed:
                    result.fixes_applied.append(entry)
                else:
                    result.fixes_blocked.append(entry)
                self.trace.event(
                    "apply_fixes",
                    "guardrail.write_allowed" if allowed else "guardrail.write_blocked",
                    **entry,
                )
            self.trace.event(
                "summarize",
                "action",
                summary=result.summary,
                comments=len(result.comments),
                fixes_applied=len(result.fixes_applied),
                fixes_blocked=len(result.fixes_blocked),
            )
        except KilledError as exc:
            result.killed = True
            result.summary = str(exc)
            self.trace.event("kill", "killed by operator", reason=str(exc))
        except RuntimeError as exc:
            result.summary = str(exc)
            self.trace.event("error", "run_stopped", reason=str(exc))
        return result
