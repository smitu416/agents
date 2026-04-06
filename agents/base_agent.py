"""
BaseAgent: shared run loop, heartbeat, and Claude API wrapper.
All 5 agents inherit from this class.
"""
from __future__ import annotations
import asyncio
import json
import logging
import time
import uuid
from abc import ABC, abstractmethod
from datetime import datetime
from pathlib import Path

import anthropic

from core.config import (
    AGENT_POLL_INTERVAL_SEC, HEARTBEAT_INTERVAL_SEC,
    CLAUDE_REQUEST_TIMEOUT_SEC, MAX_CONCURRENT_CLAUDE_CALLS,
    WORKSPACE_DIR,
)
from core.cost_tracker import record_usage
from core.database import AgentHeartbeat, Message, db, init_database
from core.exceptions import BudgetExceededError
from core.message_bus import MessageBus
from core.models import AgentName, MessageType
from core.task_queue import TaskQueue

logger = logging.getLogger(__name__)

# Global semaphore to cap concurrent Claude calls across all agents
_claude_semaphore: asyncio.Semaphore | None = None


def _get_semaphore() -> asyncio.Semaphore:
    global _claude_semaphore
    if _claude_semaphore is None:
        _claude_semaphore = asyncio.Semaphore(MAX_CONCURRENT_CLAUDE_CALLS)
    return _claude_semaphore


class BaseAgent(ABC):
    name: str = "base_agent"
    model: str = "claude-sonnet-4-6"

    def __init__(self) -> None:
        self._client = anthropic.Anthropic()
        self._bus = MessageBus()
        self._queue = TaskQueue()
        self._loop_count = 0
        self._last_heartbeat = 0.0
        self._log_dir = WORKSPACE_DIR / "_system_logs"
        self._log_dir.mkdir(parents=True, exist_ok=True)
        self._log_file = self._log_dir / f"{self.name}.jsonl"
        self._setup_logging()

    def _setup_logging(self) -> None:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter(
            f"%(asctime)s [{self.name}] %(levelname)s %(message)s"
        ))
        logging.getLogger().addHandler(handler)
        logging.getLogger().setLevel(logging.INFO)

    def _log(self, level: str, message: str, task_id: str | None = None,
             extra: dict | None = None) -> None:
        entry = {
            "ts": datetime.utcnow().isoformat(),
            "agent": self.name,
            "level": level,
            "task_id": task_id,
            "message": message,
            **(extra or {}),
        }
        with self._log_file.open("a") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        getattr(logger, level.lower(), logger.info)(message)

    async def run(self) -> None:
        """Main agent loop. Runs until cancelled."""
        self._register_heartbeat()
        self._log("INFO", f"{self.name} started")
        while True:
            try:
                await self._send_heartbeat()
                messages = await asyncio.to_thread(
                    self._bus.poll, self.name
                )
                for msg in messages:
                    try:
                        await self.process_message(msg)
                        await asyncio.to_thread(self._bus.mark_processed, msg.id)
                    except Exception as e:
                        self._log("ERROR", f"Error processing message {msg.id}: {e}")

                task = await asyncio.to_thread(self._queue.claim, self.name)
                if task:
                    self._log("INFO", f"Claimed task: {task.title}", task_id=task.id)
                    try:
                        await asyncio.to_thread(self._queue.start, task.id)
                        await self.process_task(task)
                    except BudgetExceededError as e:
                        self._log("WARNING", str(e), task_id=task.id)
                        await self._handle_budget_exceeded(task)
                    except Exception as e:
                        self._log("ERROR", f"Task failed: {e}", task_id=task.id)
                        await self._handle_task_error(task, str(e))

                self._loop_count += 1
                await self._update_heartbeat_loop_count()
            except asyncio.CancelledError:
                self._log("INFO", f"{self.name} shutting down")
                break
            except Exception as e:
                self._log("ERROR", f"Unexpected error in run loop: {e}")

            await asyncio.sleep(AGENT_POLL_INTERVAL_SEC)

    @abstractmethod
    async def process_message(self, message: Message) -> None:
        """Handle an inbound message. Must be overridden by subclasses."""

    @abstractmethod
    async def process_task(self, task) -> None:
        """Process a claimed task. Must be overridden by subclasses."""

    async def call_claude(
        self,
        system: str,
        messages: list[dict],
        project_id: str,
        task_id: str | None = None,
        max_tokens: int = 8192,
    ) -> str:
        """
        Thread-safe Claude API call with rate limiting and cost recording.
        Returns the text content of the response.
        """
        async with _get_semaphore():
            response = await asyncio.to_thread(
                self._call_claude_sync, system, messages, max_tokens
            )
        # Record cost
        usage = response.usage
        await asyncio.to_thread(
            record_usage,
            project_id, self.name, self.model,
            usage.input_tokens, usage.output_tokens,
            task_id,
        )
        return response.content[0].text

    def _call_claude_sync(
        self, system: str, messages: list[dict], max_tokens: int
    ) -> anthropic.types.Message:
        """Synchronous Claude call with exponential backoff on rate limits."""
        delays = [1, 2, 4, 8, 16]
        for i, delay in enumerate(delays):
            try:
                return self._client.messages.create(
                    model=self.model,
                    max_tokens=max_tokens,
                    system=system,
                    messages=messages,
                    timeout=CLAUDE_REQUEST_TIMEOUT_SEC,
                )
            except anthropic.RateLimitError:
                if i == len(delays) - 1:
                    raise
                self._log("WARNING", f"Rate limited; retrying in {delay}s")
                time.sleep(delay)
            except anthropic.APIStatusError as e:
                if e.status_code in (529, 503) and i < len(delays) - 1:
                    self._log("WARNING", f"API overloaded ({e.status_code}); retrying in {delay}s")
                    time.sleep(delay)
                else:
                    raise
        raise RuntimeError("Claude API call failed after all retries")

    def _register_heartbeat(self) -> None:
        with db:
            AgentHeartbeat.insert(
                agent_name=self.name,
                last_seen=datetime.utcnow(),
                status="running",
                loop_count=0,
            ).on_conflict(
                conflict_target=[AgentHeartbeat.agent_name],
                update={AgentHeartbeat.last_seen: datetime.utcnow(),
                        AgentHeartbeat.status: "running"}
            ).execute()

    async def _send_heartbeat(self) -> None:
        now = time.monotonic()
        if now - self._last_heartbeat >= HEARTBEAT_INTERVAL_SEC:
            await asyncio.to_thread(self._write_heartbeat)
            self._last_heartbeat = now

    def _write_heartbeat(self) -> None:
        with db:
            AgentHeartbeat.update(
                last_seen=datetime.utcnow(),
                status="running",
            ).where(AgentHeartbeat.agent_name == self.name).execute()

    async def _update_heartbeat_loop_count(self) -> None:
        if self._loop_count % 10 == 0:
            count = self._loop_count
            await asyncio.to_thread(
                lambda: AgentHeartbeat.update(loop_count=count)
                .where(AgentHeartbeat.agent_name == self.name).execute()
            )

    async def _handle_task_error(self, task, error: str) -> None:
        from core.exceptions import MaxRetriesExceededError
        try:
            await asyncio.to_thread(self._queue.fail, task.id, error, retry=True)
        except MaxRetriesExceededError:
            self._log("ERROR", f"Max retries exceeded for task {task.id}", task_id=task.id)
            self._bus.publish(
                from_agent=self.name,
                to_agent=AgentName.PM,
                message_type=MessageType.AGENT_BLOCKED,
                payload={"task_id": task.id, "error": error, "title": task.title},
                project_id=task.project_id,
                task_id=task.id,
            )

    async def _handle_budget_exceeded(self, task) -> None:
        self._bus.publish(
            from_agent=self.name,
            to_agent=AgentName.PM,
            message_type=MessageType.BUDGET_WARNING,
            payload={"task_id": task.id, "message": "Budget exceeded during task execution"},
            project_id=task.project_id,
            task_id=task.id,
        )

    def get_workspace(self, project_id: str) -> Path:
        """Return (and create) the workspace directory for a project."""
        ws = WORKSPACE_DIR / project_id
        ws.mkdir(parents=True, exist_ok=True)
        return ws
