"""
Generic adapter: no language-specific tooling.
Runs a configurable shell command for tests.
Used when language is unknown or the project uses custom scripts.
"""
from __future__ import annotations
import os
import subprocess
import time

from .base_adapter import AbstractAdapter, TestResult, LintResult


class GenericAdapter(AbstractAdapter):
    language = "generic"

    def run_tests(self, test_dir: str, timeout: int = 60) -> TestResult:
        """
        Run tests using the TEST_COMMAND environment variable,
        or skip if not configured.
        """
        cmd = os.environ.get("AGENTS_TEST_COMMAND", "")
        if not cmd:
            return TestResult(
                passed=0, failed=0, errors=0,
                output="No test command configured (set AGENTS_TEST_COMMAND env var)."
            )
        start = time.monotonic()
        result = subprocess.run(
            cmd, shell=True, capture_output=True, text=True,
            timeout=timeout, cwd=test_dir,
        )
        duration = time.monotonic() - start
        output = result.stdout + result.stderr
        if result.returncode == 0:
            return TestResult(passed=1, failed=0, errors=0,
                              output=output[:4000], duration_seconds=round(duration, 2))
        return TestResult(passed=0, failed=1, errors=0,
                          output=output[:4000], duration_seconds=round(duration, 2))

    def get_codegen_prompt_addition(self) -> str:
        return "Write clean, well-documented code with explicit error handling."

    def get_test_command_hint(self) -> str:
        return os.environ.get("AGENTS_TEST_COMMAND", "your test command here")
