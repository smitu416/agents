"""
Task queue: claim, complete, fail, and retry logic for the agents.
Uses SQLite BEGIN IMMEDIATE transactions to prevent concurrent claim races.
"""
from __future__ import annotations
import json
import uuid
from datetime import datetime
from typing import Callable

from peewee import fn

from .database import Task, db
from .exceptions import TaskClaimError, TaskNotFoundError, MaxRetriesExceededError
from .config import MAX_TASK_RETRIES


class TaskQueue:

    @staticmethod
    def enqueue(
        project_id: str,
        title: str,
        description: str,
        assigned_to: str,
        depends_on: list[str] | None = None,
        priority: int = 3,
        parent_task_id: str | None = None,
    ) -> str:
        """Add a new task to the queue. Returns the new task ID."""
        task_id = str(uuid.uuid4())
        with db:
            Task.create(
                id=task_id,
                project_id=project_id,
                parent_task_id=parent_task_id,
                title=title,
                description=description,
                assigned_to=assigned_to,
                status="pending",
                priority=priority,
                depends_on=json.dumps(depends_on or []),
                retry_count=0,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            )
        return task_id

    @staticmethod
    def claim(agent_name: str, project_id: str | None = None) -> Task | None:
        """
        Atomically claim the highest-priority pending task for this agent
        whose dependencies are all completed.
        Returns None if no eligible task is available.
        """
        with db.atomic("IMMEDIATE"):
            query = (
                Task
                .select()
                .where(
                    Task.assigned_to == agent_name,
                    Task.status == "pending",
                )
                .order_by(Task.priority.asc(), Task.created_at.asc())
            )
            if project_id:
                query = query.where(Task.project_id == project_id)

            for task in query:
                if _dependencies_met(task):
                    task.status = "claimed"
                    task.claimed_at = datetime.utcnow()
                    task.updated_at = datetime.utcnow()
                    task.save()
                    return task
        return None

    @staticmethod
    def start(task_id: str) -> None:
        """Mark a claimed task as in_progress."""
        with db:
            rows = (
                Task
                .update(status="in_progress", updated_at=datetime.utcnow())
                .where(Task.id == task_id, Task.status == "claimed")
                .execute()
            )
            if rows == 0:
                raise TaskClaimError(f"Task {task_id} is not in 'claimed' state")

    @staticmethod
    def complete(task_id: str, result: dict, cost_usd: float = 0.0) -> None:
        """Mark a task as done with its result payload."""
        with db:
            Task.update(
                status="done",
                result=json.dumps(result),
                cost_usd=Task.cost_usd + cost_usd,
                completed_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            ).where(Task.id == task_id).execute()

    @staticmethod
    def fail(task_id: str, error: str, retry: bool = True) -> None:
        """
        Mark a task as failed.
        If retry=True and retry count < MAX_TASK_RETRIES, reset to pending.
        Otherwise mark as blocked and raise MaxRetriesExceededError.
        """
        try:
            task = Task.get_by_id(task_id)
        except Task.DoesNotExist:
            raise TaskNotFoundError(task_id)

        new_retry_count = task.retry_count + 1
        if retry and new_retry_count < MAX_TASK_RETRIES:
            with db:
                Task.update(
                    status="pending",
                    retry_count=new_retry_count,
                    error=error,
                    updated_at=datetime.utcnow(),
                ).where(Task.id == task_id).execute()
        else:
            with db:
                Task.update(
                    status="blocked",
                    retry_count=new_retry_count,
                    error=error,
                    updated_at=datetime.utcnow(),
                ).where(Task.id == task_id).execute()
            raise MaxRetriesExceededError(
                f"Task {task_id} failed {new_retry_count} time(s): {error}"
            )

    @staticmethod
    def get_pending_count(project_id: str) -> int:
        return Task.select().where(
            Task.project_id == project_id,
            Task.status == "pending",
        ).count()

    @staticmethod
    def get_blocked_tasks(project_id: str) -> list[Task]:
        return list(Task.select().where(
            Task.project_id == project_id,
            Task.status == "blocked",
        ))

    @staticmethod
    def get_stale_tasks(timeout_seconds: float) -> list[Task]:
        """Return tasks in_progress for longer than timeout_seconds."""
        from datetime import timedelta
        cutoff = datetime.utcnow() - timedelta(seconds=timeout_seconds)
        return list(Task.select().where(
            Task.status == "in_progress",
            Task.claimed_at < cutoff,
        ))

    @staticmethod
    def reset_to_pending(task_id: str) -> None:
        """Reset a stale or blocked task back to pending for re-processing."""
        with db:
            Task.update(
                status="pending",
                claimed_at=None,
                updated_at=datetime.utcnow(),
            ).where(Task.id == task_id).execute()


def _dependencies_met(task: Task) -> bool:
    """Check that all tasks listed in task.depends_on are in 'done' status."""
    dep_ids = task.get_depends_on()
    if not dep_ids:
        return True
    done_count = Task.select().where(
        Task.id.in_(dep_ids),
        Task.status == "done",
    ).count()
    return done_count == len(dep_ids)
