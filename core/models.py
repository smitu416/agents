"""
Data models for the multi-agent system.
All inter-agent communication and state is represented by these dataclasses.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class ProjectStatus(str, Enum):
    PLANNING = "planning"
    IN_PROGRESS = "in_progress"
    INSPECTION = "inspection"
    DONE = "done"
    PAUSED = "paused"
    FAILED = "failed"


class TaskStatus(str, Enum):
    PENDING = "pending"
    CLAIMED = "claimed"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    FAILED = "failed"
    BLOCKED = "blocked"


class AgentName(str, Enum):
    PM = "pm_agent"
    PLAN = "plan_agent"
    CODEGEN = "codegen_agent"
    INSPECTION = "inspection_agent"
    MONITOR = "monitor_agent"
    HUMAN = "human"


class MessageType(str, Enum):
    TASK_RESULT = "task_result"
    PLAN_READY = "plan_ready"
    CODE_READY = "code_ready"
    TASK_FEEDBACK = "task_feedback"
    INSPECTION_COMPLETE = "inspection_complete"
    ALERT = "alert"
    BUDGET_WARNING = "budget_warning"
    CHECKPOINT_REQUEST = "checkpoint_request"
    CHECKPOINT_RESPONSE = "checkpoint_response"
    HEARTBEAT = "heartbeat"
    AGENT_BLOCKED = "agent_blocked"
    SYSTEM_STATUS = "system_status"


class AlertSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class CheckpointReason(str, Enum):
    PLAN_READY = "plan_ready_for_review"
    INSPECTION_COMPLETE = "inspection_complete_review"
    CRITICAL_ALERT = "critical_alert"
    MAX_RETRIES_EXCEEDED = "max_retries_exceeded"
    BUDGET_EXCEEDED = "budget_exceeded"
    AMBIGUOUS_REQUIREMENT = "ambiguous_requirement"


class InspectionRecommendation(str, Enum):
    APPROVE = "approve"
    REVISE = "revise"
    ESCALATE = "escalate"


class ArtifactType(str, Enum):
    SPEC = "spec"
    TASK_BREAKDOWN = "task_breakdown"
    ARCHITECTURE = "architecture"
    CODE_FILE = "code_file"
    TEST_FILE = "test_file"
    INSPECTION_REPORT = "inspection_report"
    BACKUP = "backup"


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


@dataclass
class LintIssue:
    file: str
    line: int | None
    severity: str  # "error", "warning", "info"
    message: str
    rule: str = ""


@dataclass
class LintResult:
    passed: bool
    issues: list[LintIssue] = field(default_factory=list)


@dataclass
class InspectionIssue:
    file: str
    line: int | None
    severity: str  # "critical", "high", "medium", "low"
    description: str
    category: str = ""  # "security", "quality", "logic", "style"


@dataclass
class TaskPayload:
    """Structured result posted back from any agent."""
    task_id: str
    status: str  # "success" | "failure"
    summary: str
    artifact_ids: list[str] = field(default_factory=list)
    error: str | None = None


@dataclass
class FeedbackPayload:
    """Inspection → CodeGen feedback."""
    task_id: str
    code_quality: str  # "pass" | "fail" | "warn"
    issues: list[dict[str, Any]] = field(default_factory=list)
    test_results: dict[str, Any] = field(default_factory=dict)
    spec_conformance: str = "pass"  # "pass" | "fail"
    recommendation: str = InspectionRecommendation.APPROVE
    retry_count: int = 0


@dataclass
class AlertPayload:
    severity: str
    metric: str
    value: Any
    message: str
    threshold: Any = None
    process_id: str | None = None


@dataclass
class CheckpointPayload:
    reason: str
    summary: str
    options: list[str] = field(default_factory=list)
    blocking_task_id: str | None = None
    artifact_paths: list[str] = field(default_factory=list)
