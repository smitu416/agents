"""
Message bus: publish/subscribe/poll using SQLite messages table.
All agent-to-agent communication goes through here — no direct calls.
"""
from __future__ import annotations
import json
import uuid
from datetime import datetime

from .database import Message, db
from .models import AgentName, MessageType


class MessageBus:
    """
    Thin wrapper around the Message table.
    Agents publish messages and poll for their own unread messages.
    """

    @staticmethod
    def publish(
        from_agent: str,
        to_agent: str,
        message_type: str,
        payload: dict,
        project_id: str,
        task_id: str | None = None,
    ) -> str:
        """Write a message to the bus. Returns the new message ID."""
        msg_id = str(uuid.uuid4())
        with db:
            Message.create(
                id=msg_id,
                from_agent=from_agent,
                to_agent=to_agent,
                message_type=message_type,
                payload=json.dumps(payload),
                project_id=project_id,
                task_id=task_id,
                status="unread",
                created_at=datetime.utcnow(),
            )
        return msg_id

    @staticmethod
    def poll(agent_name: str, project_id: str | None = None) -> list[Message]:
        """
        Return all unread messages addressed to this agent (or broadcast).
        Optionally filter by project_id.
        Marks returned messages as 'read'.
        """
        query = (
            Message
            .select()
            .where(
                Message.status == "unread",
                (Message.to_agent == agent_name) | (Message.to_agent == "broadcast")
            )
            .order_by(Message.created_at.asc())
        )
        if project_id:
            query = query.where(Message.project_id == project_id)

        messages = list(query)
        if messages:
            ids = [m.id for m in messages]
            with db:
                Message.update(status="read").where(Message.id.in_(ids)).execute()
        return messages

    @staticmethod
    def mark_processed(message_id: str) -> None:
        with db:
            Message.update(status="processed").where(Message.id == message_id).execute()

    @staticmethod
    def broadcast(
        from_agent: str,
        message_type: str,
        payload: dict,
        project_id: str,
    ) -> str:
        return MessageBus.publish(
            from_agent=from_agent,
            to_agent="broadcast",
            message_type=message_type,
            payload=payload,
            project_id=project_id,
        )

    @staticmethod
    def get_unprocessed_checkpoints(project_id: str) -> list[Message]:
        """Return approved/rejected checkpoint responses not yet processed by PM."""
        return list(
            Message
            .select()
            .where(
                Message.project_id == project_id,
                Message.message_type == MessageType.CHECKPOINT_RESPONSE,
                Message.status == "unread",
                Message.to_agent == AgentName.PM,
            )
            .order_by(Message.created_at.asc())
        )
