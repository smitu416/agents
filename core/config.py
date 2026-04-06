"""
Central configuration for the multi-agent system.
Override via environment variables or agents.yaml in the target project.
"""
from __future__ import annotations
import os
from pathlib import Path

# ── Claude model assignments ──────────────────────────────────────────────────
MODEL_PM = os.environ.get("AGENTS_MODEL_PM", "claude-opus-4-6")
MODEL_PLAN = os.environ.get("AGENTS_MODEL_PLAN", "claude-sonnet-4-6")
MODEL_CODEGEN = os.environ.get("AGENTS_MODEL_CODEGEN", "claude-sonnet-4-6")
MODEL_INSPECTION = os.environ.get("AGENTS_MODEL_INSPECTION", "claude-sonnet-4-6")
MODEL_MONITOR = os.environ.get("AGENTS_MODEL_MONITOR", "claude-haiku-4-5-20251001")

# ── Agent loop timings ────────────────────────────────────────────────────────
AGENT_POLL_INTERVAL_SEC = float(os.environ.get("AGENTS_POLL_INTERVAL", "2"))
MONITOR_POLL_INTERVAL_SEC = float(os.environ.get("AGENTS_MONITOR_INTERVAL", "10"))
HEARTBEAT_INTERVAL_SEC = float(os.environ.get("AGENTS_HEARTBEAT_INTERVAL", "30"))
HEARTBEAT_TIMEOUT_SEC = float(os.environ.get("AGENTS_HEARTBEAT_TIMEOUT", "90"))
TASK_STALE_TIMEOUT_SEC = float(os.environ.get("AGENTS_TASK_STALE_SEC", "600"))  # 10 min

# ── Task retry limits ─────────────────────────────────────────────────────────
MAX_TASK_RETRIES = int(os.environ.get("AGENTS_MAX_RETRIES", "3"))

# ── Claude API concurrency ────────────────────────────────────────────────────
MAX_CONCURRENT_CLAUDE_CALLS = int(os.environ.get("AGENTS_MAX_CONCURRENT_CLAUDE", "2"))
CLAUDE_REQUEST_TIMEOUT_SEC = int(os.environ.get("AGENTS_CLAUDE_TIMEOUT", "300"))

# ── Inspection thresholds ─────────────────────────────────────────────────────
TEST_EXECUTION_TIMEOUT_SEC = int(os.environ.get("AGENTS_TEST_TIMEOUT", "60"))
MIN_CRITERIA_MET_RATIO = float(os.environ.get("AGENTS_MIN_CRITERIA_RATIO", "0.8"))

# ── Cost estimation (USD per 1M tokens, approximate) ─────────────────────────
# Used only for budget tracking; actual costs may differ
COST_PER_1M_INPUT = {
    "claude-opus-4-6": 15.0,
    "claude-sonnet-4-6": 3.0,
    "claude-haiku-4-5-20251001": 0.25,
}
COST_PER_1M_OUTPUT = {
    "claude-opus-4-6": 75.0,
    "claude-sonnet-4-6": 15.0,
    "claude-haiku-4-5-20251001": 1.25,
}

# ── Paths ─────────────────────────────────────────────────────────────────────
AGENTS_ROOT = Path(__file__).parent.parent
WORKSPACE_DIR = AGENTS_ROOT / "workspace"
DATA_DIR = AGENTS_ROOT / "data"
TEMPLATES_DIR = AGENTS_ROOT / "templates"

# ── API server ────────────────────────────────────────────────────────────────
API_HOST = os.environ.get("AGENTS_API_HOST", "127.0.0.1")
API_PORT = int(os.environ.get("AGENTS_API_PORT", "8080"))
DASHBOARD_PORT = int(os.environ.get("AGENTS_DASHBOARD_PORT", "8765"))


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """Estimate USD cost for a Claude API call."""
    input_cost = COST_PER_1M_INPUT.get(model, 3.0) * input_tokens / 1_000_000
    output_cost = COST_PER_1M_OUTPUT.get(model, 15.0) * output_tokens / 1_000_000
    return round(input_cost + output_cost, 6)
