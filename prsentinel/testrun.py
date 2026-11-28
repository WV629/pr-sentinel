"""Run the fixture target's tests in a sandbox copy.

pytest if available, otherwise a stdlib fallback that imports the test
module and calls every test_* function directly (no fixtures). ruff is
run when present and skipped otherwise — the absence is reported, not
hidden.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
import tempfile
import traceback
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class TestResult:
    passed: bool
    summary: str
    failures: list[str] = field(default_factory=list)
    runner: str = "pytest"
    ruff_output: str = ""


def _run_pytest(workdir: Path) -> TestResult | None:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"],
        cwd=workdir,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    tail = (proc.stdout + proc.stderr).strip().splitlines()
    failures = [ln for ln in tail if "FAILED" in ln or "ERROR" in ln]
    summary = tail[-1] if tail else "(no pytest output)"
    return TestResult(
        passed=proc.returncode == 0, summary=summary, failures=failures, runner="pytest"
    )


def _run_fallback(workdir: Path) -> TestResult:
    """Stdlib fallback: call test_* functions directly, no fixtures."""
    failures, ran = [], 0
    for test_file in sorted(workdir.glob("test_*.py")):
        spec = importlib.util.spec_from_file_location(test_file.stem, test_file)
        if spec is None or spec.loader is None:
            continue
        module = importlib.util.module_from_spec(spec)
        sys.path.insert(0, str(workdir))
        try:
            spec.loader.exec_module(module)
            for name in dir(module):
                if name.startswith("test_"):
                    ran += 1
                    try:
                        getattr(module, name)()
                    except Exception:  # noqa: BLE001 — a test fn may raise anything; record it as a failure
                        failures.append(f"{test_file.name}::{name}")
                        traceback.print_exc(limit=1)
        finally:
            sys.path.pop(0)
    summary = (
        f"{ran - len(failures)} passed, {len(failures)} failed (stdlib fallback runner)"
    )
    return TestResult(
        passed=not failures,
        summary=summary,
        failures=failures,
        runner="stdlib-fallback",
    )


def run_tests(target_dir: Path) -> TestResult:
    """Copy target_dir to a temp dir and run its tests there (sandbox)."""
    with tempfile.TemporaryDirectory(prefix="prsentinel-") as tmp:
        workdir = Path(tmp) / "target"
        shutil.copytree(target_dir, workdir)
        try:
            result = _run_pytest(workdir)
        except (subprocess.TimeoutExpired, FileNotFoundError):
            result = None
        if result is None:
            # pytest missing or failed to launch: fall back, and say so.
            try:
                import pytest  # noqa: F401
            except ImportError:
                result = _run_fallback(workdir)
            else:
                result = TestResult(
                    passed=False,
                    summary="pytest errored on launch",
                    failures=["pytest launch error"],
                    runner="pytest",
                )
        ruff = shutil.which("ruff") or (Path(sys.executable).parent / "ruff")
        if ruff and Path(ruff).exists():
            proc = subprocess.run(
                [str(ruff), "check", "."],
                cwd=workdir,
                check=False,
                capture_output=True,
                text=True,
                timeout=60,
            )
            result.ruff_output = (proc.stdout + proc.stderr).strip() or "ruff: clean"
        else:
            result.ruff_output = (
                "ruff not installed — lint skipped (reported, not hidden)"
            )
        return result
