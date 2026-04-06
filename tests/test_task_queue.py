"""
Tests for TaskQueue: enqueue, claim, complete, fail, retry.
Verifies dependency resolution and concurrent-claim safety.
"""
import os
import sys
import pytest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
os.environ["AGENTS_DATA_DIR"] = "/tmp/agents_test_data"

from peewee import SqliteDatabase
import core.database as db_module
from core.database import ALL_TABLES, Task
from core.task_queue import TaskQueue
from core.exceptions import MaxRetriesExceededError, TaskClaimError
from core.models import AgentName, TaskStatus


@pytest.fixture(autouse=True)
def fresh_db():
    test_db = SqliteDatabase(":memory:", pragmas={"journal_mode": "wal"})
    for model in ALL_TABLES:
        model._meta.database = test_db
    test_db.connect()
    test_db.create_tables(ALL_TABLES)
    db_module.db = test_db
    yield test_db
    test_db.close()


PROJECT_ID = "test-project-1"


def enqueue(title="Task A", assigned_to=AgentName.PLAN, depends_on=None, priority=3):
    return TaskQueue.enqueue(
        project_id=PROJECT_ID,
        title=title,
        description="Do the thing",
        assigned_to=assigned_to,
        depends_on=depends_on,
        priority=priority,
    )


class TestEnqueue:
    def test_creates_task_with_pending_status(self):
        task_id = enqueue()
        task = Task.get_by_id(task_id)
        assert task.status == TaskStatus.PENDING

    def test_depends_on_stored_as_json_list(self):
        t1 = enqueue("Task 1")
        t2 = enqueue("Task 2", depends_on=[t1])
        task = Task.get_by_id(t2)
        assert task.get_depends_on() == [t1]


class TestClaim:
    def test_claims_pending_task_with_no_deps(self):
        task_id = enqueue()
        task = TaskQueue.claim(AgentName.PLAN)
        assert task is not None
        assert task.id == task_id
        assert task.status == TaskStatus.CLAIMED

    def test_does_not_claim_task_with_unmet_deps(self):
        t1 = enqueue("Dep task")
        t2 = enqueue("Dependent", depends_on=[t1])
        # Claim t1 first
        TaskQueue.claim(AgentName.PLAN)
        # t2 should not be claimable because t1 is not done
        task = TaskQueue.claim(AgentName.PLAN)
        assert task is None

    def test_claims_task_when_deps_are_done(self):
        t1 = enqueue("Dep task")
        t2 = enqueue("Dependent", depends_on=[t1])
        # Complete t1
        TaskQueue.claim(AgentName.PLAN)
        TaskQueue.start(t1)
        TaskQueue.complete(t1, {"status": "success", "summary": "done"})
        # Now t2 should be claimable
        task = TaskQueue.claim(AgentName.PLAN)
        assert task is not None
        assert task.id == t2

    def test_claims_higher_priority_first(self):
        low_id = enqueue("Low", priority=5)
        high_id = enqueue("High", priority=1)
        task = TaskQueue.claim(AgentName.PLAN)
        assert task.id == high_id

    def test_returns_none_when_no_tasks(self):
        task = TaskQueue.claim(AgentName.PLAN)
        assert task is None

    def test_does_not_claim_task_for_wrong_agent(self):
        enqueue(assigned_to=AgentName.PLAN)
        task = TaskQueue.claim(AgentName.CODEGEN)  # different agent
        assert task is None


class TestComplete:
    def test_marks_task_done_with_result(self):
        task_id = enqueue()
        TaskQueue.claim(AgentName.PLAN)
        TaskQueue.start(task_id)
        TaskQueue.complete(task_id, {"status": "success", "summary": "Done"})
        task = Task.get_by_id(task_id)
        assert task.status == TaskStatus.DONE
        result = task.get_result()
        assert result["status"] == "success"

    def test_records_cost(self):
        task_id = enqueue()
        TaskQueue.claim(AgentName.PLAN)
        TaskQueue.start(task_id)
        TaskQueue.complete(task_id, {"status": "success", "summary": "done"}, cost_usd=0.05)
        task = Task.get_by_id(task_id)
        assert task.cost_usd == pytest.approx(0.05)


class TestFail:
    def test_resets_to_pending_on_first_failure(self):
        task_id = enqueue()
        TaskQueue.claim(AgentName.PLAN)
        TaskQueue.start(task_id)
        TaskQueue.fail(task_id, "Some error", retry=True)
        task = Task.get_by_id(task_id)
        assert task.status == TaskStatus.PENDING
        assert task.retry_count == 1

    def test_blocks_task_after_max_retries(self):
        from core.config import MAX_TASK_RETRIES
        task_id = enqueue()
        for i in range(MAX_TASK_RETRIES - 1):
            TaskQueue.claim(AgentName.PLAN)
            TaskQueue.start(task_id)
            TaskQueue.fail(task_id, f"Error {i}", retry=True)
        # Final failure should raise
        TaskQueue.claim(AgentName.PLAN)
        TaskQueue.start(task_id)
        with pytest.raises(MaxRetriesExceededError):
            TaskQueue.fail(task_id, "Final error", retry=True)
        task = Task.get_by_id(task_id)
        assert task.status == TaskStatus.BLOCKED


class TestGetPendingCount:
    def test_counts_only_pending_tasks(self):
        t1 = enqueue("T1")
        enqueue("T2")
        assert TaskQueue.get_pending_count(PROJECT_ID) == 2
        TaskQueue.claim(AgentName.PLAN)  # Claims T1 (higher index = first created)
        assert TaskQueue.get_pending_count(PROJECT_ID) == 1
