"""
Abstract adapter: language-agnostic interface for test runners and linters.
Inspection Agent uses adapters to remain language-independent.
"""
from __future__ import annotations
from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class TestResult:
    passed: int
    failed: int
    errors: int
    output: str
    duration_seconds: float = 0.0

    @property
    def all_passed(self) -> bool:
        return self.failed == 0 and self.errors == 0

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "failed": self.failed,
            "errors": self.errors,
            "output": self.output,
            "duration_seconds": self.duration_seconds,
            "all_passed": self.all_passed,
        }


@dataclass
class LintIssue:
    file: str
    line: int | None
    severity: str   # "error" | "warning" | "info"
    message: str
    rule: str = ""


@dataclass
class LintResult:
    passed: bool
    issues: list[LintIssue] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "issues": [
                {"file": i.file, "line": i.line, "severity": i.severity,
                 "message": i.message, "rule": i.rule}
                for i in self.issues
            ],
        }


class AbstractAdapter(ABC):
    """
    Each language adapter implements this interface.
    Adapters are stateless; they receive directory paths and return results.
    """
    language: str = "generic"

    @abstractmethod
    def run_tests(self, test_dir: str, timeout: int = 60) -> TestResult:
        """Execute tests and return a TestResult."""

    def lint(self, src_dir: str) -> LintResult:
        """Run static analysis. Default implementation: always passes."""
        return LintResult(passed=True)

    def get_codegen_prompt_addition(self) -> str:
        """
        Extra instructions injected into CodeGen agent's system prompt.
        Return language-specific coding rules.
        """
        return ""

    def get_test_command_hint(self) -> str:
        """Human-readable test command for the spec document."""
        return "Run your test suite"


def get_adapter(language: str) -> AbstractAdapter:
    """Factory: return the adapter for the given language string."""
    from .python_adapter import PythonAdapter
    from .nodejs_adapter import NodeJSAdapter
    from .go_adapter import GoAdapter
    from .generic_adapter import GenericAdapter

    registry: dict[str, type[AbstractAdapter]] = {
        "python": PythonAdapter,
        "nodejs": NodeJSAdapter,
        "node": NodeJSAdapter,
        "go": GoAdapter,
        "generic": GenericAdapter,
    }
    cls = registry.get(language.lower(), GenericAdapter)
    return cls()
