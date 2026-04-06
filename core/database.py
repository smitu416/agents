"""
Database schema and initialization using Peewee ORM with SQLite (WAL mode).
All agents share this single SQLite file via polling.
"""
from __future__ import annotations
import json
import os
from datetime import datetime
from pathlib import Path

from peewee import (
    Model, SqliteDatabase, CharField, TextField, IntegerField,
    FloatField, DateTimeField, BooleanField, AutoField
)

# Database path — resolved at import time from environment or default
_DB_DIR = Path(os.environ.get("AGENTS_DATA_DIR", Path(__file__).parent.parent / "data"))
_DB_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = _DB_DIR / "message_bus.db"

db = SqliteDatabase(
    str(DB_PATH),
    pragmas={
        "journal_mode": "wal",       # WAL mode: concurrent readers + one writer
        "foreign_keys": 1,
        "synchronous": "NORMAL",     # Faster writes, still crash-safe with WAL
        "cache_size": -64 * 1024,    # 64 MB page cache
        "busy_timeout": 5000,        # Wait 5s before SQLITE_BUSY error
    }
)


class BaseModel(Model):
    class Meta:
        database = db


class Project(BaseModel):
    id = CharField(primary_key=True)          # UUID
    name = CharField()
    description = TextField()
    status = CharField(default="planning")
    language = CharField(default="python")    # "python" | "nodejs" | "go" | "generic"
    template = CharField(default="generic")   # matches templates/*.yaml
    target_dir = TextField(default="")        # absolute path; empty = internal workspace
    budget_usd = FloatField(default=0.0)      # 0 = unlimited
    parallel_tasks = IntegerField(default=2)
    # JSON-encoded checkpoint config: {"after_plan": true, "after_inspection": false}
    checkpoint_config = TextField(default='{"after_plan": true, "after_inspection": false}')
    metadata = TextField(default="{}")        # JSON blob for extra constraints
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

    def get_checkpoint_config(self) -> dict:
        return json.loads(self.checkpoint_config)

    def get_metadata(self) -> dict:
        return json.loads(self.metadata)


class Task(BaseModel):
    id = CharField(primary_key=True)
    project_id = CharField()
    parent_task_id = CharField(null=True)
    title = CharField()
    description = TextField()
    assigned_to = CharField()               # AgentName value
    status = CharField(default="pending")  # TaskStatus value
    priority = IntegerField(default=3)     # 1 (highest) – 5 (lowest)
    depends_on = TextField(default="[]")   # JSON list of Task IDs
    retry_count = IntegerField(default=0)
    cost_usd = FloatField(default=0.0)
    claimed_at = DateTimeField(null=True)
    completed_at = DateTimeField(null=True)
    result = TextField(null=True)          # JSON TaskPayload
    error = TextField(null=True)
    created_at = DateTimeField(default=datetime.utcnow)
    updated_at = DateTimeField(default=datetime.utcnow)

    def get_depends_on(self) -> list[str]:
        return json.loads(self.depends_on)

    def get_result(self) -> dict | None:
        return json.loads(self.result) if self.result else None


class Message(BaseModel):
    id = CharField(primary_key=True)
    from_agent = CharField()
    to_agent = CharField()                 # agent name or "broadcast"
    message_type = CharField()            # MessageType value
    payload = TextField(default="{}")    # JSON blob
    project_id = CharField()
    task_id = CharField(null=True)
    status = CharField(default="unread") # "unread" | "read" | "processed"
    created_at = DateTimeField(default=datetime.utcnow)

    def get_payload(self) -> dict:
        return json.loads(self.payload)


class Artifact(BaseModel):
    id = CharField(primary_key=True)
    project_id = CharField()
    task_id = CharField()
    artifact_type = CharField()           # ArtifactType value
    file_path = TextField()               # Absolute path in workspace/
    content_hash = CharField(default="")  # SHA256 for change detection
    version = IntegerField(default=1)
    created_at = DateTimeField(default=datetime.utcnow)


class AgentHeartbeat(BaseModel):
    agent_name = CharField(primary_key=True)
    last_seen = DateTimeField(default=datetime.utcnow)
    status = CharField(default="idle")   # "running" | "idle" | "error"
    current_task_id = CharField(null=True)
    loop_count = IntegerField(default=0)
    metadata = TextField(default="{}")

    def get_metadata(self) -> dict:
        return json.loads(self.metadata)


class CheckpointRequest(BaseModel):
    id = CharField(primary_key=True)
    project_id = CharField()
    requested_by = CharField()
    reason = CharField()
    context = TextField(default="{}")    # JSON: relevant artifacts, state summary
    status = CharField(default="pending")  # "pending" | "approved" | "rejected"
    human_response = TextField(null=True)  # human decision + optional instructions
    created_at = DateTimeField(default=datetime.utcnow)
    resolved_at = DateTimeField(null=True)

    def get_context(self) -> dict:
        return json.loads(self.context)


class CostLedger(BaseModel):
    id = AutoField()
    project_id = CharField()
    task_id = CharField(null=True)
    agent = CharField()
    model = CharField()
    input_tokens = IntegerField(default=0)
    output_tokens = IntegerField(default=0)
    usd = FloatField(default=0.0)
    created_at = DateTimeField(default=datetime.utcnow)


ALL_TABLES = [
    Project, Task, Message, Artifact,
    AgentHeartbeat, CheckpointRequest, CostLedger
]


def init_database() -> None:
    """Create all tables if they don't exist. Safe to call multiple times."""
    with db:
        db.create_tables(ALL_TABLES, safe=True)
