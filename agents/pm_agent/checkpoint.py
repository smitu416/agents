"""Checkpoint gate logic: creates and resolves human approval requests."""
from __future__ import annotations
import json
import uuid
from datetime import datetime

from core.database import CheckpointRequest, db
from core.exceptions import CheckpointError
from core.message_bus import MessageBus
from core.models import MessageType, AgentName, CheckpointReason


def create_checkpoint(
    project_id: str,
    requested_by: str,
    reason: str,
    summary: str,
    options: list[str] | None = None,
    blocking_task_id: str | None = None,
    artifact_paths: list[str] | None = None,
) -> str:
    """
    Create a checkpoint request and publish it to the message bus.
    Returns the checkpoint request ID.
    The HTTP API will expose this to the human operator.
    """
    cp_id = str(uuid.uuid4())
    context = json.dumps({
        "summary": summary,
        "options": options or ["approve", "reject"],
        "blocking_task_id": blocking_task_id,
        "artifact_paths": artifact_paths or [],
    })
    with db:
        CheckpointRequest.create(
            id=cp_id,
            project_id=project_id,
            requested_by=requested_by,
            reason=reason,
            context=context,
            status="pending",
            created_at=datetime.utcnow(),
        )
    # Also publish to message bus so PM can track it
    MessageBus.publish(
        from_agent=requested_by,
        to_agent=AgentName.HUMAN,
        message_type=MessageType.CHECKPOINT_REQUEST,
        payload={"checkpoint_id": cp_id, "reason": reason, "summary": summary},
        project_id=project_id,
        task_id=blocking_task_id,
    )
    return cp_id


def get_pending_checkpoint(project_id: str) -> CheckpointRequest | None:
    """Return the oldest pending checkpoint for a project, or None."""
    return (
        CheckpointRequest
        .select()
        .where(
            CheckpointRequest.project_id == project_id,
            CheckpointRequest.status == "pending",
        )
        .order_by(CheckpointRequest.created_at.asc())
        .first()
    )


def resolve_checkpoint(checkpoint_id: str, decision: str, instructions: str = "") -> None:
    """
    Mark a checkpoint as approved or rejected.
    Called by the HTTP API when the human operator responds.
    """
    if decision not in ("approved", "rejected"):
        raise CheckpointError(f"Invalid decision '{decision}'. Must be 'approved' or 'rejected'.")
    with db:
        rows = CheckpointRequest.update(
            status=decision,
            human_response=json.dumps({"decision": decision, "instructions": instructions}),
            resolved_at=datetime.utcnow(),
        ).where(
            CheckpointRequest.id == checkpoint_id,
            CheckpointRequest.status == "pending",
        ).execute()
    if rows == 0:
        raise CheckpointError(f"Checkpoint {checkpoint_id} not found or already resolved")
