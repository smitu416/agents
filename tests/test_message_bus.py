"""
Tests for MessageBus: publish, poll, mark_processed.
Uses an in-memory SQLite database to avoid filesystem side effects.
"""
import os
import sys
import pytest
from pathlib import Path

# Make agents/ root importable
sys.path.insert(0, str(Path(__file__).parent.parent))

# Use an in-memory database for tests
os.environ["AGENTS_DATA_DIR"] = "/tmp/agents_test_data"

from peewee import SqliteDatabase
import core.database as db_module
from core.database import ALL_TABLES, init_database, Message
from core.message_bus import MessageBus
from core.models import MessageType, AgentName


@pytest.fixture(autouse=True)
def fresh_db(tmp_path):
    """Each test gets a fresh in-memory SQLite database."""
    test_db = SqliteDatabase(":memory:", pragmas={"journal_mode": "wal"})
    # Rebind all models to the test DB
    for model in ALL_TABLES:
        model._meta.database = test_db
    test_db.connect()
    test_db.create_tables(ALL_TABLES)
    # Also patch db_module.db so transactions work
    db_module.db = test_db
    yield test_db
    test_db.close()
    # Restore the original DB reference
    for model in ALL_TABLES:
        model._meta.database = db_module.db


def _pub(from_agent="pm_agent", to_agent="plan_agent",
         message_type=MessageType.TASK_RESULT, payload=None, project_id="proj-1"):
    return MessageBus.publish(
        from_agent=from_agent,
        to_agent=to_agent,
        message_type=message_type,
        payload=payload or {"key": "value"},
        project_id=project_id,
    )


class TestPublish:
    def test_returns_uuid_string(self):
        msg_id = _pub()
        assert isinstance(msg_id, str)
        assert len(msg_id) == 36  # UUID format

    def test_message_stored_as_unread(self):
        msg_id = _pub()
        msg = Message.get_by_id(msg_id)
        assert msg.status == "unread"

    def test_payload_serialized_correctly(self):
        _pub(payload={"x": 42, "y": "hello"})
        msg = Message.select().first()
        data = msg.get_payload()
        assert data["x"] == 42
        assert data["y"] == "hello"


class TestPoll:
    def test_returns_messages_addressed_to_agent(self):
        _pub(to_agent="plan_agent")
        _pub(to_agent="codegen_agent")  # should NOT be returned
        msgs = MessageBus.poll("plan_agent")
        assert len(msgs) == 1
        assert msgs[0].to_agent == "plan_agent"

    def test_marks_messages_as_read(self):
        _pub(to_agent="plan_agent")
        MessageBus.poll("plan_agent")
        # Second poll should return nothing
        msgs2 = MessageBus.poll("plan_agent")
        assert msgs2 == []

    def test_broadcast_received_by_any_agent(self):
        MessageBus.broadcast(
            from_agent="pm_agent",
            message_type=MessageType.SYSTEM_STATUS,
            payload={"status": "ok"},
            project_id="proj-1",
        )
        msgs = MessageBus.poll("plan_agent")
        assert len(msgs) == 1
        assert msgs[0].to_agent == "broadcast"

    def test_returns_empty_when_no_messages(self):
        msgs = MessageBus.poll("pm_agent")
        assert msgs == []

    def test_ordered_by_created_at_ascending(self):
        for i in range(3):
            _pub(payload={"order": i})
        msgs = MessageBus.poll("plan_agent")
        payloads = [m.get_payload()["order"] for m in msgs]
        assert payloads == [0, 1, 2]


class TestMarkProcessed:
    def test_sets_status_to_processed(self):
        msg_id = _pub()
        MessageBus.poll("plan_agent")  # mark as read first
        MessageBus.mark_processed(msg_id)
        msg = Message.get_by_id(msg_id)
        assert msg.status == "processed"
