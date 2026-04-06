"""
Plan Creation Agent: generates technical specs and task breakdowns.
Reads project requirements from the task, writes artifacts to workspace.
"""
from __future__ import annotations
import asyncio
import hashlib
import json
import uuid
from datetime import datetime
from pathlib import Path

from core.config import MODEL_PLAN, WORKSPACE_DIR, TEMPLATES_DIR
from core.database import Project, Artifact, db
from core.message_bus import MessageBus
from core.models import AgentName, MessageType, ArtifactType
from core.task_queue import TaskQueue

from agents.base_agent import BaseAgent
from .spec_generator import (
    SPEC_SYSTEM_PROMPT, BREAKDOWN_SYSTEM_PROMPT, ARCHITECTURE_SYSTEM_PROMPT,
    get_spec_prompt, write_artifact,
)


class PlanCreationAgent(BaseAgent):
    name = AgentName.PLAN
    model = MODEL_PLAN

    async def process_message(self, message) -> None:
        # Plan agent has no inbound messages to handle beyond task assignments
        pass

    async def process_task(self, task) -> None:
        payload = json.loads(task.description)
        instructions = payload.get("instructions", task.title)

        project = Project.get_by_id(task.project_id)
        ws = self.get_workspace(task.project_id)
        plans_dir = ws / "plans"
        plans_dir.mkdir(parents=True, exist_ok=True)

        # Load template hints
        template_hints = self._load_template(project.template)

        # Summarize existing code in target_dir
        existing_summary = await asyncio.to_thread(
            self._summarize_dir, project.target_dir
        )

        spec_prompt = get_spec_prompt(
            project_name=project.name,
            description=project.description,
            language=project.language,
            template_hints=template_hints,
            existing_summary=existing_summary,
        )

        self._log("INFO", "Generating specification document", task_id=task.id)

        # Turn 1: Full specification
        spec_text = await self.call_claude(
            system=SPEC_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": spec_prompt}],
            project_id=task.project_id,
            task_id=task.id,
            max_tokens=8192,
        )
        spec_path = plans_dir / "spec.md"
        await asyncio.to_thread(write_artifact, spec_path, spec_text)
        spec_artifact_id = await asyncio.to_thread(
            self._register_artifact, task.project_id, task.id,
            ArtifactType.SPEC, str(spec_path), spec_text,
        )

        # Turn 2: Architecture diagram
        self._log("INFO", "Generating architecture document", task_id=task.id)
        arch_text = await self.call_claude(
            system=ARCHITECTURE_SYSTEM_PROMPT,
            messages=[
                {"role": "user", "content": spec_prompt},
                {"role": "assistant", "content": spec_text},
                {"role": "user", "content": "Now produce the architecture document with ASCII diagrams."},
            ],
            project_id=task.project_id,
            task_id=task.id,
            max_tokens=4096,
        )
        arch_path = plans_dir / "architecture.md"
        await asyncio.to_thread(write_artifact, arch_path, arch_text)
        await asyncio.to_thread(
            self._register_artifact, task.project_id, task.id,
            ArtifactType.ARCHITECTURE, str(arch_path), arch_text,
        )

        # Turn 3: Task breakdown JSON
        self._log("INFO", "Generating task breakdown", task_id=task.id)
        breakdown_text = await self.call_claude(
            system=BREAKDOWN_SYSTEM_PROMPT,
            messages=[
                {"role": "user", "content": spec_prompt},
                {"role": "assistant", "content": spec_text},
                {"role": "user", "content": "Produce the implementation task breakdown JSON."},
            ],
            project_id=task.project_id,
            task_id=task.id,
            max_tokens=4096,
        )
        breakdown_path = plans_dir / "task_breakdown.json"
        await asyncio.to_thread(write_artifact, breakdown_path, breakdown_text)
        breakdown_artifact_id = await asyncio.to_thread(
            self._register_artifact, task.project_id, task.id,
            ArtifactType.TASK_BREAKDOWN, str(breakdown_path), breakdown_text,
        )

        # Complete task and notify PM
        result = {
            "status": "success",
            "summary": f"Specification complete: {spec_path.name}",
            "artifact_ids": [spec_artifact_id, breakdown_artifact_id],
        }
        await asyncio.to_thread(self._queue.complete, task.id, result)

        self._bus.publish(
            from_agent=self.name,
            to_agent=AgentName.PM,
            message_type=MessageType.PLAN_READY,
            payload={
                "task_id": task.id,
                "artifact_paths": [str(spec_path), str(arch_path), str(breakdown_path)],
                "spec_path": str(spec_path),
            },
            project_id=task.project_id,
            task_id=task.id,
        )
        self._log("INFO", "Plan creation complete", task_id=task.id)

    def _load_template(self, template_name: str) -> str:
        """Load hints from templates/{name}.yaml if it exists."""
        template_file = TEMPLATES_DIR / f"{template_name}.yaml"
        if template_file.exists():
            return template_file.read_text(encoding="utf-8")
        return ""

    def _summarize_dir(self, target_dir: str) -> str:
        path = Path(target_dir)
        if not path.exists():
            return ""
        skip = {"__pycache__", ".git", "node_modules", "venv", ".venv", ".mypy_cache"}
        files = [
            str(f.relative_to(path))
            for f in path.rglob("*")
            if f.is_file() and not any(p in skip for p in f.parts)
        ]
        return "Existing files:\n" + "\n".join(f"  {f}" for f in files[:60]) if files else ""

    def _register_artifact(
        self, project_id: str, task_id: str,
        artifact_type: str, file_path: str, content: str,
    ) -> str:
        artifact_id = str(uuid.uuid4())
        content_hash = hashlib.sha256(content.encode()).hexdigest()
        with db:
            Artifact.create(
                id=artifact_id,
                project_id=project_id,
                task_id=task_id,
                artifact_type=artifact_type,
                file_path=file_path,
                content_hash=content_hash,
                version=1,
                created_at=datetime.utcnow(),
            )
        return artifact_id
