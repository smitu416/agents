"""
Project Manager Agent: orchestrates the entire pipeline.
- Receives projects from humans via the message bus
- Decomposes requirements into tasks using Claude opus
- Assigns tasks to specialist agents
- Manages checkpoints and recovery
"""
from __future__ import annotations
import asyncio
import json
import logging
import uuid
from datetime import datetime
from pathlib import Path

from core.config import MODEL_PM, WORKSPACE_DIR
from core.database import Project, Task, Artifact, db
from core.exceptions import MaxRetriesExceededError, BudgetExceededError
from core.message_bus import MessageBus
from core.models import (
    AgentName, MessageType, ProjectStatus, TaskStatus,
    CheckpointReason, AlertSeverity,
)
from core.task_queue import TaskQueue

from agents.base_agent import BaseAgent
from .checkpoint import create_checkpoint, get_pending_checkpoint
from .decomposer import (
    DECOMPOSE_SYSTEM_PROMPT, build_decompose_prompt, parse_task_graph, resolve_dependencies
)
from .recovery import find_dead_agents, reclaim_stale_tasks, get_project_failure_summary

logger = logging.getLogger(__name__)


class ProjectManagerAgent(BaseAgent):
    name = AgentName.PM
    model = MODEL_PM

    async def run(self) -> None:
        """Extended run loop: also performs periodic recovery checks."""
        self._register_heartbeat()
        self._log("INFO", "PM Agent started")
        recovery_tick = 0
        while True:
            try:
                await self._send_heartbeat()
                messages = await asyncio.to_thread(self._bus.poll, self.name)
                for msg in messages:
                    try:
                        await self.process_message(msg)
                        await asyncio.to_thread(self._bus.mark_processed, msg.id)
                    except Exception as e:
                        self._log("ERROR", f"Message processing error: {e}")

                # Every 30 iterations (~60s), run recovery checks
                recovery_tick += 1
                if recovery_tick % 30 == 0:
                    await asyncio.to_thread(self._run_recovery)

                self._loop_count += 1
                await self._update_heartbeat_loop_count()
            except asyncio.CancelledError:
                self._log("INFO", "PM Agent shutting down")
                break
            except Exception as e:
                self._log("ERROR", f"Unexpected error: {e}")

            await asyncio.sleep(2)

    async def process_message(self, message) -> None:
        payload = message.get_payload()
        mtype = message.message_type

        if mtype == MessageType.TASK_RESULT:
            await self._on_task_result(message, payload)
        elif mtype == MessageType.PLAN_READY:
            await self._on_plan_ready(message, payload)
        elif mtype == MessageType.CODE_READY:
            await self._on_code_ready(message, payload)
        elif mtype == MessageType.INSPECTION_COMPLETE:
            await self._on_inspection_complete(message, payload)
        elif mtype == MessageType.AGENT_BLOCKED:
            await self._on_agent_blocked(message, payload)
        elif mtype == MessageType.ALERT:
            await self._on_alert(message, payload)
        elif mtype == MessageType.BUDGET_WARNING:
            await self._on_budget_warning(message, payload)
        elif mtype == MessageType.CHECKPOINT_RESPONSE:
            await self._on_checkpoint_response(message, payload)

    async def process_task(self, task) -> None:
        """PM's own tasks: start_project type tasks."""
        payload = json.loads(task.description)
        if payload.get("action") == "start_project":
            await self._start_project(task, payload)

    # ── Project startup ────────────────────────────────────────────────────────

    async def start_new_project(
        self,
        name: str,
        description: str,
        language: str = "python",
        template: str = "generic",
        target_dir: str = "",
        budget_usd: float = 0.0,
        parallel_tasks: int = 2,
        checkpoint_config: dict | None = None,
    ) -> str:
        """
        Public API: create a project and enqueue a start_project task for PM itself.
        Returns the project ID.
        """
        project_id = str(uuid.uuid4())
        cp_config = checkpoint_config or {"after_plan": True, "after_inspection": False}
        ws = WORKSPACE_DIR / project_id
        ws.mkdir(parents=True, exist_ok=True)
        effective_target = target_dir or str(ws)

        with db:
            Project.create(
                id=project_id,
                name=name,
                description=description,
                status=ProjectStatus.PLANNING,
                language=language,
                template=template,
                target_dir=effective_target,
                budget_usd=budget_usd,
                parallel_tasks=parallel_tasks,
                checkpoint_config=json.dumps(cp_config),
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            )
        # Enqueue a self-task to decompose the project
        TaskQueue.enqueue(
            project_id=project_id,
            title="Decompose project requirements",
            description=json.dumps({
                "action": "start_project",
                "project_id": project_id,
            }),
            assigned_to=AgentName.PM,
            priority=1,
        )
        self._log("INFO", f"Project '{name}' created: {project_id}")
        return project_id

    async def _start_project(self, task, payload: dict) -> None:
        project_id = payload["project_id"]
        project = Project.get_by_id(project_id)

        # Summarize existing code if target_dir has content
        existing_summary = await asyncio.to_thread(
            self._summarize_existing_code, project.target_dir
        )

        prompt = build_decompose_prompt(
            project_name=project.name,
            description=project.description,
            language=project.language,
            template=project.template,
            existing_code_summary=existing_summary,
        )
        self._log("INFO", f"Decomposing project: {project.name}", task_id=task.id)

        response = await self.call_claude(
            system=DECOMPOSE_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": prompt}],
            project_id=project_id,
            task_id=task.id,
        )
        raw_tasks = parse_task_graph(response)
        resolve_dependencies(raw_tasks)

        # Build title→id map to wire up depends_on
        title_to_id: dict[str, str] = {}
        for raw in raw_tasks:
            tid = str(uuid.uuid4())
            title_to_id[raw["title"]] = tid

        with db:
            for raw in raw_tasks:
                dep_ids = [title_to_id[t] for t in raw.get("depends_on_titles", [])]
                Task.create(
                    id=title_to_id[raw["title"]],
                    project_id=project_id,
                    title=raw["title"],
                    description=json.dumps({
                        "instructions": raw["description"],
                        "acceptance_criteria": raw.get("acceptance_criteria", []),
                    }),
                    assigned_to=raw["assigned_to"],
                    status=TaskStatus.PENDING,
                    priority=raw.get("priority", 3),
                    depends_on=json.dumps(dep_ids),
                    created_at=datetime.utcnow(),
                    updated_at=datetime.utcnow(),
                )
            Project.update(
                status=ProjectStatus.IN_PROGRESS,
                updated_at=datetime.utcnow(),
            ).where(Project.id == project_id).execute()

        self._log("INFO", f"Created {len(raw_tasks)} tasks for project {project_id}")
        await asyncio.to_thread(
            self._queue.complete, task.id,
            {"status": "success", "summary": f"Created {len(raw_tasks)} tasks"},
        )

    def _summarize_existing_code(self, target_dir: str) -> str:
        """Return a brief summary of files in target_dir (if any)."""
        path = Path(target_dir)
        if not path.exists():
            return ""
        files = [
            str(f.relative_to(path))
            for f in path.rglob("*")
            if f.is_file() and not any(
                part.startswith(".") or part in ("__pycache__", "node_modules", "venv", ".venv")
                for part in f.parts
            )
        ]
        if not files:
            return ""
        sample = files[:50]
        return "Existing files:\n" + "\n".join(f"  {f}" for f in sample)

    # ── Message handlers ───────────────────────────────────────────────────────

    async def _on_task_result(self, message, payload: dict) -> None:
        task_id = payload.get("task_id")
        self._log("INFO", f"Task result received: {task_id}")

    async def _on_plan_ready(self, message, payload: dict) -> None:
        project_id = message.project_id
        project = Project.get_by_id(project_id)
        cp_config = project.get_checkpoint_config()

        if cp_config.get("after_plan", True):
            artifact_paths = payload.get("artifact_paths", [])
            cp_id = await asyncio.to_thread(
                create_checkpoint,
                project_id, AgentName.PM,
                CheckpointReason.PLAN_READY,
                "Plan Agent has completed the technical specification. Please review before code generation begins.",
                ["approve", "reject"],
                message.task_id,
                artifact_paths,
            )
            self._log("INFO", f"Checkpoint created for plan review: {cp_id}")
        else:
            self._log("INFO", "Plan ready; auto-continuing to code generation (checkpoint disabled)")

    async def _on_code_ready(self, message, payload: dict) -> None:
        self._log("INFO", f"Code ready for inspection: task={message.task_id}")

    async def _on_inspection_complete(self, message, payload: dict) -> None:
        project_id = message.project_id
        recommendation = payload.get("recommendation", "approve")
        task_id = payload.get("original_task_id")

        if recommendation == "approve":
            self._log("INFO", f"Inspection approved for task {task_id}")
            project = Project.get_by_id(project_id)
            cp_config = project.get_checkpoint_config()
            if cp_config.get("after_inspection", False):
                await asyncio.to_thread(
                    create_checkpoint,
                    project_id, AgentName.PM,
                    CheckpointReason.INSPECTION_COMPLETE,
                    "Inspection passed. Review before finalizing.",
                    ["approve", "reject"],
                    task_id,
                    payload.get("artifact_paths", []),
                )
        elif recommendation == "revise":
            self._log("INFO", f"Requesting code revision for task {task_id}")
            self._bus.publish(
                from_agent=AgentName.PM,
                to_agent=AgentName.CODEGEN,
                message_type=MessageType.TASK_FEEDBACK,
                payload=payload,
                project_id=project_id,
                task_id=task_id,
            )
        else:  # escalate
            await asyncio.to_thread(
                create_checkpoint,
                project_id, AgentName.PM,
                CheckpointReason.MAX_RETRIES_EXCEEDED,
                f"Inspection agent recommends escalation for task {task_id}. Manual intervention required.",
                ["approve", "reject"],
                task_id,
            )

    async def _on_agent_blocked(self, message, payload: dict) -> None:
        project_id = message.project_id
        task_id = payload.get("task_id")
        error = payload.get("error", "Unknown error")
        await asyncio.to_thread(
            create_checkpoint,
            project_id, AgentName.PM,
            CheckpointReason.MAX_RETRIES_EXCEEDED,
            f"Task '{payload.get('title', task_id)}' has been blocked after max retries.\nError: {error}",
            ["approve and retry", "reject and skip"],
            task_id,
        )

    async def _on_alert(self, message, payload: dict) -> None:
        severity = payload.get("severity", "warning")
        if severity == AlertSeverity.CRITICAL:
            await asyncio.to_thread(
                create_checkpoint,
                message.project_id, AgentName.PM,
                CheckpointReason.CRITICAL_ALERT,
                f"Critical alert: {payload.get('message', 'Unknown')}",
                ["continue", "pause"],
            )

    async def _on_budget_warning(self, message, payload: dict) -> None:
        project_id = message.project_id
        await asyncio.to_thread(
            create_checkpoint,
            project_id, AgentName.PM,
            CheckpointReason.BUDGET_EXCEEDED,
            "Project has exceeded its API cost budget. Approve to increase budget or reject to stop.",
            ["approve (increase budget)", "reject (stop project)"],
        )
        with db:
            Project.update(
                status=ProjectStatus.PAUSED,
                updated_at=datetime.utcnow(),
            ).where(Project.id == project_id).execute()

    async def _on_checkpoint_response(self, message, payload: dict) -> None:
        decision = payload.get("decision")
        instructions = payload.get("instructions", "")
        project_id = message.project_id
        self._log("INFO", f"Checkpoint response: {decision}. Instructions: {instructions}")
        if decision == "approved":
            with db:
                Project.update(
                    status=ProjectStatus.IN_PROGRESS,
                    updated_at=datetime.utcnow(),
                ).where(Project.id == project_id).execute()

    # ── Recovery ───────────────────────────────────────────────────────────────

    def _run_recovery(self) -> None:
        dead = find_dead_agents()
        if dead:
            logger.warning(f"Dead agents detected: {dead}")
        reset = reclaim_stale_tasks()
        if reset:
            logger.info(f"Reset {len(reset)} stale tasks")
