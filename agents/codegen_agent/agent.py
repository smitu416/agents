"""
Program Generation Agent: generates source code and tests from specs.
Supports iterative revision based on Inspection Agent feedback.
"""
from __future__ import annotations
import asyncio
import hashlib
import json
import uuid
from datetime import datetime
from pathlib import Path

from adapters.base_adapter import get_adapter
from core.config import MODEL_CODEGEN, WORKSPACE_DIR
from core.database import Project, Artifact, Task, db
from core.exceptions import CodeParseError
from core.message_bus import MessageBus
from core.models import AgentName, MessageType, ArtifactType
from core.task_queue import TaskQueue

from agents.base_agent import BaseAgent
from .code_writer import extract_files, write_files

CODEGEN_SYSTEM_PROMPT = """\
You are an expert software engineer. Implement the requested feature according to the
specification and acceptance criteria provided.

Output rules (STRICTLY REQUIRED):
- For EVERY file you create or modify, use this exact format:
  ## File: relative/path/to/file.ext
  ```language
  <complete file content>
  ```
- Output COMPLETE file contents — never truncate with "..." or "rest of code here"
- Do not output any text outside of File blocks (no explanations before or after)
- Write production-ready code: no placeholder TODOs, no commented-out code
- Write real, meaningful tests — never `assert True` or trivial pass-through assertions

{language_rules}
"""


class ProgramGenerationAgent(BaseAgent):
    name = AgentName.CODEGEN
    model = MODEL_CODEGEN

    # Pending feedback messages keyed by task_id
    _pending_feedback: dict[str, dict] = {}

    async def process_message(self, message) -> None:
        if message.message_type == MessageType.TASK_FEEDBACK:
            payload = message.get_payload()
            task_id = payload.get("task_id")
            if task_id:
                self._pending_feedback[task_id] = payload
                self._log("INFO", f"Feedback received for task {task_id}")

    async def process_task(self, task) -> None:
        project = Project.get_by_id(task.project_id)
        adapter = get_adapter(project.language)
        ws = self.get_workspace(task.project_id)

        target_dir = project.target_dir if project.target_dir else str(ws / "src")
        backup_dir = str(ws / "backups" / task.id)

        payload = json.loads(task.description)
        instructions = payload.get("instructions", task.title)
        criteria = payload.get("acceptance_criteria", [])

        # Load spec for context
        spec_text = self._load_spec(task.project_id)

        # Check if this is a revision (feedback present)
        feedback = self._pending_feedback.pop(task.id, None)
        if feedback:
            prompt = self._build_revision_prompt(instructions, criteria, spec_text, feedback)
            self._log("INFO", f"Revising code based on inspection feedback", task_id=task.id)
        else:
            prompt = self._build_initial_prompt(instructions, criteria, spec_text)
            self._log("INFO", f"Generating code for: {task.title}", task_id=task.id)

        language_rules = adapter.get_codegen_prompt_addition()
        system = CODEGEN_SYSTEM_PROMPT.format(language_rules=language_rules)

        # Retry up to 2 times on parse error
        files = None
        for attempt in range(3):
            response = await self.call_claude(
                system=system,
                messages=[{"role": "user", "content": prompt}],
                project_id=task.project_id,
                task_id=task.id,
                max_tokens=8192,
            )
            try:
                files = extract_files(response)
                break
            except CodeParseError as e:
                if attempt < 2:
                    self._log("WARNING", f"Code parse error (attempt {attempt+1}): {e}", task_id=task.id)
                    prompt = (
                        prompt + "\n\nIMPORTANT: Your previous response did not contain "
                        "any '## File: ...' blocks. You MUST use that exact format for every file."
                    )
                else:
                    raise

        # Write files
        written = await asyncio.to_thread(write_files, files, target_dir, backup_dir)
        self._log("INFO", f"Wrote {len(written)} files", task_id=task.id)

        # Register artifacts
        artifact_ids = []
        for abs_path in written:
            content = Path(abs_path).read_text(encoding="utf-8")
            artifact_id = await asyncio.to_thread(
                self._register_artifact, task.project_id, task.id, abs_path, content
            )
            artifact_ids.append(artifact_id)

        result = {
            "status": "success",
            "summary": f"Generated {len(written)} files",
            "artifact_ids": artifact_ids,
            "written_paths": written,
        }
        await asyncio.to_thread(self._queue.complete, task.id, result)

        # Notify PM that code is ready for inspection
        self._bus.publish(
            from_agent=self.name,
            to_agent=AgentName.PM,
            message_type=MessageType.CODE_READY,
            payload={
                "task_id": task.id,
                "written_paths": written,
                "artifact_ids": artifact_ids,
                "target_dir": target_dir,
            },
            project_id=task.project_id,
            task_id=task.id,
        )

    def _load_spec(self, project_id: str) -> str:
        spec_path = WORKSPACE_DIR / project_id / "plans" / "spec.md"
        if spec_path.exists():
            return spec_path.read_text(encoding="utf-8")
        return ""

    def _build_initial_prompt(self, instructions: str, criteria: list, spec: str) -> str:
        parts = []
        if spec:
            parts.append(f"# Technical Specification\n{spec[:6000]}")
        parts.append(f"# Task Instructions\n{instructions}")
        if criteria:
            parts.append("# Acceptance Criteria\n" + "\n".join(f"- {c}" for c in criteria))
        parts.append("Implement the task now. Output all files using the required format.")
        return "\n\n".join(parts)

    def _build_revision_prompt(self, instructions: str, criteria: list,
                                spec: str, feedback: dict) -> str:
        issues = feedback.get("issues", [])
        test_results = feedback.get("test_results", {})
        issue_text = "\n".join(
            f"- [{i.get('severity', '?').upper()}] {i.get('file', '?')}:{i.get('line', '?')} — {i.get('description', '')}"
            for i in issues
        ) or "No specific issues listed."
        test_text = (
            f"Tests: {test_results.get('passed', 0)} passed, "
            f"{test_results.get('failed', 0)} failed\n"
            f"{test_results.get('output', '')[:2000]}"
        )
        parts = []
        if spec:
            parts.append(f"# Technical Specification\n{spec[:3000]}")
        parts.append(f"# Original Task\n{instructions}")
        parts.append(f"# Inspection Issues\n{issue_text}")
        parts.append(f"# Test Results\n{test_text}")
        parts.append(
            "Revise the code to fix ALL issues above. "
            "Output the complete revised files using the required format."
        )
        return "\n\n".join(parts)

    def _register_artifact(self, project_id: str, task_id: str,
                            abs_path: str, content: str) -> str:
        artifact_id = str(uuid.uuid4())
        rel = Path(abs_path)
        atype = ArtifactType.TEST_FILE if "test" in rel.name.lower() else ArtifactType.CODE_FILE
        content_hash = hashlib.sha256(content.encode()).hexdigest()
        with db:
            Artifact.create(
                id=artifact_id,
                project_id=project_id,
                task_id=task_id,
                artifact_type=atype,
                file_path=abs_path,
                content_hash=content_hash,
                version=1,
                created_at=datetime.utcnow(),
            )
        return artifact_id
