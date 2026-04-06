"""Recovery logic: detect stale agents, reset stuck tasks, handle failures."""
from __future__ import annotations
import logging
from datetime import datetime, timedelta

from core.config import HEARTBEAT_TIMEOUT_SEC, TASK_STALE_TIMEOUT_SEC
from core.database import AgentHeartbeat, Task, db
from core.task_queue import TaskQueue

logger = logging.getLogger(__name__)


def find_dead_agents(timeout_sec: float = HEARTBEAT_TIMEOUT_SEC) -> list[str]:
    """Return names of agents whose heartbeat is older than timeout_sec."""
    cutoff = datetime.utcnow() - timedelta(seconds=timeout_sec)
    dead = []
    for hb in AgentHeartbeat.select():
        if hb.last_seen < cutoff and hb.status != "idle":
            dead.append(hb.agent_name)
    return dead


def reclaim_stale_tasks(timeout_sec: float = TASK_STALE_TIMEOUT_SEC) -> list[str]:
    """
    Find tasks that have been in_progress longer than timeout_sec and reset
    them to pending so another agent loop iteration can re-claim them.
    Returns list of reset task IDs.
    """
    stale = TaskQueue.get_stale_tasks(timeout_sec)
    reset_ids = []
    for task in stale:
        logger.warning(f"Resetting stale task {task.id} ({task.title})")
        TaskQueue.reset_to_pending(task.id)
        reset_ids.append(task.id)
    return reset_ids


def get_project_failure_summary(project_id: str) -> dict:
    """Return counts of task statuses for a project (used for health checks)."""
    from peewee import fn
    rows = (
        Task
        .select(Task.status, fn.COUNT(Task.id).alias("count"))
        .where(Task.project_id == project_id)
        .group_by(Task.status)
    )
    return {row.status: row.count for row in rows}
