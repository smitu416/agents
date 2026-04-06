"""Go adapter: go test for tests, go vet for linting."""
from __future__ import annotations
import re
import subprocess
import time
from pathlib import Path

from .base_adapter import AbstractAdapter, TestResult, LintResult, LintIssue


class GoAdapter(AbstractAdapter):
    language = "go"

    def run_tests(self, test_dir: str, timeout: int = 60) -> TestResult:
        start = time.monotonic()
        work_dir = Path(test_dir)

        result = subprocess.run(
            ["go", "test", "./...", "-v", "-count=1"],
            capture_output=True, text=True, timeout=timeout, cwd=str(work_dir),
        )
        duration = time.monotonic() - start
        output = result.stdout + result.stderr

        passed = len(re.findall(r"--- PASS:", output))
        failed = len(re.findall(r"--- FAIL:", output))
        errors = 1 if result.returncode != 0 and failed == 0 else 0

        return TestResult(
            passed=passed, failed=failed, errors=errors,
            output=output[:4000], duration_seconds=round(duration, 2),
        )

    def lint(self, src_dir: str) -> LintResult:
        result = subprocess.run(
            ["go", "vet", "./..."],
            capture_output=True, text=True, timeout=60, cwd=src_dir,
        )
        if result.returncode == 0:
            return LintResult(passed=True)
        issues = []
        for line in (result.stdout + result.stderr).splitlines():
            issues.append(LintIssue(
                file=src_dir, line=None, severity="error",
                message=line, rule="go vet",
            ))
        return LintResult(passed=False, issues=issues)

    def get_codegen_prompt_addition(self) -> str:
        return (
            "Write idiomatic Go. Handle all errors explicitly — no `_` for errors. "
            "Use interfaces for testability. Write table-driven tests with testing.T. "
            "Follow Go naming conventions (camelCase for unexported, PascalCase for exported)."
        )

    def get_test_command_hint(self) -> str:
        return "go test ./..."
