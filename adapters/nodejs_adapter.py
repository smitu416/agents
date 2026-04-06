"""Node.js adapter: jest for tests, eslint for linting."""
from __future__ import annotations
import json
import subprocess
import time
from pathlib import Path

from .base_adapter import AbstractAdapter, TestResult, LintResult, LintIssue


class NodeJSAdapter(AbstractAdapter):
    language = "nodejs"

    def run_tests(self, test_dir: str, timeout: int = 60) -> TestResult:
        start = time.monotonic()
        work_dir = Path(test_dir)
        if not work_dir.exists():
            return TestResult(passed=0, failed=0, errors=1,
                              output=f"Directory not found: {test_dir}")

        result = subprocess.run(
            ["npx", "jest", "--json", "--testPathPattern", str(work_dir)],
            capture_output=True, text=True, timeout=timeout, cwd=str(work_dir),
        )
        duration = time.monotonic() - start
        output = result.stdout + result.stderr

        try:
            report = json.loads(result.stdout)
            return TestResult(
                passed=report.get("numPassedTests", 0),
                failed=report.get("numFailedTests", 0),
                errors=0,
                output=output[:4000],
                duration_seconds=round(duration, 2),
            )
        except (json.JSONDecodeError, KeyError):
            pass

        return TestResult(
            passed=0,
            failed=1 if result.returncode != 0 else 0,
            errors=0,
            output=output[:4000],
            duration_seconds=round(duration, 2),
        )

    def lint(self, src_dir: str) -> LintResult:
        result = subprocess.run(
            ["npx", "eslint", src_dir, "--format", "json"],
            capture_output=True, text=True, timeout=60,
        )
        issues = []
        try:
            report = json.loads(result.stdout)
            for file_report in report:
                for msg in file_report.get("messages", []):
                    severity = "error" if msg.get("severity") == 2 else "warning"
                    issues.append(LintIssue(
                        file=file_report.get("filePath", ""),
                        line=msg.get("line"),
                        severity=severity,
                        message=msg.get("message", ""),
                        rule=msg.get("ruleId", ""),
                    ))
        except (json.JSONDecodeError, KeyError):
            pass
        return LintResult(passed=result.returncode == 0, issues=issues)

    def get_codegen_prompt_addition(self) -> str:
        return (
            "Use TypeScript with strict mode. Prefer async/await over callbacks. "
            "Use named exports. Write Jest tests with explicit assertions. "
            "No `any` types — use proper interfaces."
        )

    def get_test_command_hint(self) -> str:
        return "npx jest"
