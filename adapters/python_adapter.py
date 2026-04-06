"""Python adapter: pytest for tests, mypy for type checking."""
from __future__ import annotations
import json
import subprocess
import time
from pathlib import Path

from .base_adapter import AbstractAdapter, TestResult, LintResult, LintIssue


class PythonAdapter(AbstractAdapter):
    language = "python"

    def run_tests(self, test_dir: str, timeout: int = 60) -> TestResult:
        """Run pytest. Uses JSON report if plugin is available, else parses stdout."""
        start = time.monotonic()
        test_path = Path(test_dir)
        if not test_path.exists():
            return TestResult(passed=0, failed=0, errors=1,
                              output=f"Test directory not found: {test_dir}")

        # Try with json-report plugin first
        report_file = Path("/tmp/pytest_report.json")
        result = subprocess.run(
            ["python3", "-m", "pytest", str(test_path),
             "--json-report", f"--json-report-file={report_file}",
             "-q", "--tb=short"],
            capture_output=True, text=True, timeout=timeout,
        )
        duration = time.monotonic() - start
        output = result.stdout + result.stderr

        # If --json-report flag rejected (plugin not installed), run without it
        if "unrecognized arguments" in output and "--json-report" in output:
            result = subprocess.run(
                ["python3", "-m", "pytest", str(test_path), "-q", "--tb=short"],
                capture_output=True, text=True, timeout=timeout,
            )
            duration = time.monotonic() - start
            output = result.stdout + result.stderr
            return _parse_pytest_stdout(output, duration)

        # Parse JSON report if available
        if report_file.exists():
            try:
                report = json.loads(report_file.read_text())
                summary = report.get("summary", {})
                return TestResult(
                    passed=summary.get("passed", 0),
                    failed=summary.get("failed", 0),
                    errors=summary.get("error", 0),
                    output=output[:4000],
                    duration_seconds=round(duration, 2),
                )
            except (json.JSONDecodeError, KeyError):
                pass

        # Fallback: parse stdout for "X passed, Y failed"
        return _parse_pytest_stdout(output, duration)

    def lint(self, src_dir: str) -> LintResult:
        """Run mypy for type checking. Returns pass if mypy not installed."""
        result = subprocess.run(
            ["python3", "-m", "mypy", src_dir, "--ignore-missing-imports",
             "--no-error-summary"],
            capture_output=True, text=True, timeout=60,
        )
        if result.returncode == 0:
            return LintResult(passed=True)

        issues = []
        for line in result.stdout.splitlines():
            parts = line.split(":", 3)
            if len(parts) >= 3:
                file_path = parts[0]
                try:
                    line_no = int(parts[1])
                except ValueError:
                    line_no = None
                message = parts[-1].strip()
                severity = "error" if "error:" in line else "warning"
                issues.append(LintIssue(
                    file=file_path, line=line_no,
                    severity=severity, message=message, rule="mypy"
                ))
        return LintResult(passed=False, issues=issues)

    def get_codegen_prompt_addition(self) -> str:
        return (
            "Use Python 3.10+. Add type hints to all functions. "
            "Follow PEP8 style. No bare `except:` clauses — always catch specific exceptions. "
            "Use dataclasses or named tuples for structured data. "
            "Write pytest tests with specific assertions — never `assert True`."
        )

    def get_test_command_hint(self) -> str:
        return "python3 -m pytest tests/ -q"


def _parse_pytest_stdout(output: str, duration: float) -> TestResult:
    """Best-effort parse of pytest's human-readable output."""
    import re
    passed = failed = errors = 0
    match = re.search(r"(\d+) passed", output)
    if match:
        passed = int(match.group(1))
    match = re.search(r"(\d+) failed", output)
    if match:
        failed = int(match.group(1))
    match = re.search(r"(\d+) error", output)
    if match:
        errors = int(match.group(1))
    return TestResult(
        passed=passed, failed=failed, errors=errors,
        output=output[:4000], duration_seconds=round(duration, 2),
    )
