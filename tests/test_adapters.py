"""
Tests for language adapters.
Verifies real test execution with sample Python code (no mocks for core behavior).
"""
import sys
import os
import textwrap
import pytest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from adapters.python_adapter import PythonAdapter
from adapters.generic_adapter import GenericAdapter
from adapters.base_adapter import get_adapter


@pytest.fixture
def sample_passing_tests(tmp_path):
    """Write a simple passing pytest test file."""
    test_file = tmp_path / "test_sample.py"
    test_file.write_text(textwrap.dedent("""\
        def add(a, b):
            return a + b

        def test_add_positive():
            assert add(2, 3) == 5

        def test_add_negative():
            assert add(-1, -2) == -3

        def test_add_zero():
            assert add(0, 0) == 0
    """))
    return tmp_path


@pytest.fixture
def sample_failing_tests(tmp_path):
    """Write a pytest file with one failing test."""
    test_file = tmp_path / "test_fail.py"
    test_file.write_text(textwrap.dedent("""\
        def test_always_fails():
            assert 1 == 2, "This test is supposed to fail"

        def test_always_passes():
            assert 1 == 1
    """))
    return tmp_path


class TestPythonAdapter:
    def test_run_tests_returns_test_result_object(self, sample_passing_tests):
        adapter = PythonAdapter()
        result = adapter.run_tests(str(sample_passing_tests))
        assert result.passed >= 0
        assert result.failed >= 0
        assert result.errors >= 0
        assert isinstance(result.output, str)

    def test_passing_tests_all_passed(self, sample_passing_tests):
        adapter = PythonAdapter()
        result = adapter.run_tests(str(sample_passing_tests))
        assert result.all_passed is True
        assert result.passed == 3
        assert result.failed == 0

    def test_failing_tests_detected(self, sample_failing_tests):
        adapter = PythonAdapter()
        result = adapter.run_tests(str(sample_failing_tests))
        assert result.all_passed is False
        assert result.failed >= 1

    def test_nonexistent_dir_returns_error(self):
        adapter = PythonAdapter()
        result = adapter.run_tests("/nonexistent/path/12345")
        assert result.errors >= 1
        assert result.all_passed is False

    def test_returns_output_string(self, sample_passing_tests):
        adapter = PythonAdapter()
        result = adapter.run_tests(str(sample_passing_tests))
        assert len(result.output) > 0

    def test_to_dict_contains_required_keys(self, sample_passing_tests):
        adapter = PythonAdapter()
        result = adapter.run_tests(str(sample_passing_tests))
        d = result.to_dict()
        assert "passed" in d
        assert "failed" in d
        assert "errors" in d
        assert "all_passed" in d
        assert "output" in d

    def test_codegen_prompt_addition_nonempty(self):
        adapter = PythonAdapter()
        prompt = adapter.get_codegen_prompt_addition()
        assert len(prompt) > 10
        assert "type" in prompt.lower() or "pep" in prompt.lower()


class TestGenericAdapter:
    def test_run_tests_without_command_returns_no_failure(self):
        os.environ.pop("AGENTS_TEST_COMMAND", None)
        adapter = GenericAdapter()
        result = adapter.run_tests("/tmp")
        # Should not count as failure when no command configured
        assert result.failed == 0
        assert "No test command" in result.output

    def test_run_tests_with_passing_command(self, tmp_path):
        os.environ["AGENTS_TEST_COMMAND"] = "echo 'tests passed'"
        try:
            adapter = GenericAdapter()
            result = adapter.run_tests(str(tmp_path))
            assert result.passed == 1
            assert result.failed == 0
        finally:
            del os.environ["AGENTS_TEST_COMMAND"]

    def test_run_tests_with_failing_command(self, tmp_path):
        os.environ["AGENTS_TEST_COMMAND"] = "exit 1"
        try:
            adapter = GenericAdapter()
            result = adapter.run_tests(str(tmp_path))
            assert result.failed == 1
        finally:
            del os.environ["AGENTS_TEST_COMMAND"]


class TestGetAdapter:
    def test_python_language_returns_python_adapter(self):
        from adapters.python_adapter import PythonAdapter
        adapter = get_adapter("python")
        assert isinstance(adapter, PythonAdapter)

    def test_unknown_language_returns_generic_adapter(self):
        adapter = get_adapter("cobol")
        assert isinstance(adapter, GenericAdapter)

    def test_case_insensitive(self):
        from adapters.python_adapter import PythonAdapter
        adapter = get_adapter("Python")
        assert isinstance(adapter, PythonAdapter)
