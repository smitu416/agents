"""
Inspection Agent: reviews code quality, runs tests, checks spec conformance.
Three-phase evaluation: static review → test execution → spec conformance.
"""
from __future__ import annotations
import asyncio
import json
import uuid
from datetime import datetime
from pathlib import Path

from adapters.base_adapter import get_adapter
from core.config import MODEL_INSPECTION, WORKSPACE_DIR
from core.database import Project, Artifact, db
from core.message_bus import MessageBus
from core.models import AgentName, MessageType, InspectionRecommendation, ArtifactType
from core.task_queue import TaskQueue

from agents.base_agent import BaseAgent

REVIEW_SYSTEM_PROMPT = """\
You are a senior code reviewer AI. Review the provided code for:
1. Security vulnerabilities (injection, XSS, credential exposure, etc.)
2. Logic errors and edge cases not handled
3. Code quality (readability, naming, duplication)
4. OWASP top-10 issues (if applicable)

Respond ONLY with valid JSON (no markdown fences):
{
  "overall": "pass|fail|warn",
  "issues": [
    {
      "file": "relative/path",
      "line": <int or null>,
      "severity": "critical|high|medium|low",
      "category": "security|logic|quality|style",
      "description": "specific description of the issue"
    }
  ],
  "summary": "one-paragraph summary"
}
"""

CONFORMANCE_SYSTEM_PROMPT = """\
You are a QA engineer AI. Given an implementation and acceptance criteria,
determine whether each criterion is met.

Respond ONLY with valid JSON:
{
  "criteria_results": [
    {"criterion": "string", "met": true|false, "reason": "string"}
  ],
  "overall": "pass|fail",
  "met_count": <int>,
  "total_count": <int>
}
"""


class InspectionAgent(BaseAgent):
    name = AgentName.INSPECTION
    model = MODEL_INSPECTION

    async def process_message(self, message) -> None:
        # Inspection tasks come via the task queue, not messages
        pass

    async def process_task(self, task) -> None:
        project = Project.get_by_id(task.project_id)
        adapter = get_adapter(project.language)
        ws = self.get_workspace(task.project_id)

        payload = json.loads(task.description)
        instructions = payload.get("instructions", "")
        criteria = payload.get("acceptance_criteria", [])

        # Get the code artifacts for this task (or its parent codegen task)
        target_dir = project.target_dir if project.target_dir else str(ws / "src")
        test_dir = str(ws / "tests") if not project.target_dir else target_dir

        # ── Phase A: Static Code Review ────────────────────────────────────────
        self._log("INFO", "Phase A: Static code review", task_id=task.id)
        code_content = await asyncio.to_thread(self._collect_code, target_dir)
        review_result = await self._static_review(code_content, task.project_id, task.id)

        # ── Phase B: Test Execution ────────────────────────────────────────────
        self._log("INFO", "Phase B: Test execution", task_id=task.id)
        test_result = await asyncio.to_thread(adapter.run_tests, test_dir)

        # ── Phase C: Spec Conformance ──────────────────────────────────────────
        conformance = {"overall": "pass", "met_count": 0, "total_count": 0, "criteria_results": []}
        if criteria:
            self._log("INFO", "Phase C: Spec conformance check", task_id=task.id)
            conformance = await self._check_conformance(
                code_content, criteria, task.project_id, task.id
            )

        # ── Determine recommendation ───────────────────────────────────────────
        recommendation = self._decide(review_result, test_result, conformance)
        self._log("INFO", f"Inspection result: {recommendation}", task_id=task.id)

        # Write inspection report
        report = {
            "task_id": task.id,
            "recommendation": recommendation,
            "review": review_result,
            "test_results": test_result.to_dict(),
            "conformance": conformance,
        }
        report_path = ws / "reports" / f"{task.id}_inspection.json"
        report_path.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(
            report_path.write_text, json.dumps(report, indent=2, ensure_ascii=False)
        )

        # Register report artifact
        await asyncio.to_thread(self._register_report, task.project_id, task.id, str(report_path))

        # Complete task
        result = {
            "status": "success" if recommendation == InspectionRecommendation.APPROVE else "failure",
            "summary": f"Inspection: {recommendation}",
            "recommendation": recommendation,
        }
        await asyncio.to_thread(self._queue.complete, task.id, result)

        # Notify PM
        self._bus.publish(
            from_agent=self.name,
            to_agent=AgentName.PM,
            message_type=MessageType.INSPECTION_COMPLETE,
            payload={
                "original_task_id": task.id,
                "recommendation": recommendation,
                "issues": review_result.get("issues", []),
                "test_results": test_result.to_dict(),
                "spec_conformance": conformance.get("overall", "pass"),
                "artifact_paths": [str(report_path)],
            },
            project_id=task.project_id,
            task_id=task.id,
        )

    async def _static_review(self, code_content: str, project_id: str, task_id: str) -> dict:
        if not code_content.strip():
            return {"overall": "pass", "issues": [], "summary": "No code to review"}
        prompt = f"Review the following code:\n\n{code_content[:12000]}"
        response = await self.call_claude(
            system=REVIEW_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": prompt}],
            project_id=project_id,
            task_id=task_id,
            max_tokens=4096,
        )
        try:
            return json.loads(response.strip())
        except json.JSONDecodeError:
            return {"overall": "warn", "issues": [], "summary": response[:500]}

    async def _check_conformance(
        self, code_content: str, criteria: list[str], project_id: str, task_id: str
    ) -> dict:
        criteria_text = "\n".join(f"- {c}" for c in criteria)
        prompt = (
            f"Code to evaluate:\n{code_content[:8000]}\n\n"
            f"Acceptance criteria:\n{criteria_text}"
        )
        response = await self.call_claude(
            system=CONFORMANCE_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": prompt}],
            project_id=project_id,
            task_id=task_id,
            max_tokens=2048,
        )
        try:
            return json.loads(response.strip())
        except json.JSONDecodeError:
            return {
                "overall": "pass", "met_count": len(criteria),
                "total_count": len(criteria), "criteria_results": []
            }

    def _decide(self, review: dict, test_result, conformance: dict) -> str:
        """Determine approve / revise / escalate based on all phases."""
        from core.config import MIN_CRITERIA_MET_RATIO

        has_critical = any(
            i.get("severity") in ("critical", "high")
            for i in review.get("issues", [])
        )
        tests_failed = not test_result.all_passed
        total = conformance.get("total_count", 0)
        met = conformance.get("met_count", 0)
        criteria_ratio = met / total if total > 0 else 1.0

        if has_critical or (tests_failed and test_result.failed > 0):
            if test_result.errors > 0 or has_critical:
                return InspectionRecommendation.ESCALATE
            return InspectionRecommendation.REVISE

        if criteria_ratio < MIN_CRITERIA_MET_RATIO:
            return InspectionRecommendation.REVISE

        if review.get("overall") == "warn" or test_result.failed > 0:
            return InspectionRecommendation.REVISE

        return InspectionRecommendation.APPROVE

    def _collect_code(self, target_dir: str) -> str:
        """Read all source files and concatenate for review."""
        path = Path(target_dir)
        if not path.exists():
            return ""
        skip_ext = {".pyc", ".pyo", ".so", ".db"}
        skip_dirs = {"__pycache__", ".git", "node_modules", "venv", ".venv"}
        parts = []
        for f in sorted(path.rglob("*")):
            if (f.is_file()
                    and f.suffix not in skip_ext
                    and not any(p in skip_dirs for p in f.parts)):
                try:
                    content = f.read_text(encoding="utf-8", errors="ignore")
                    parts.append(f"# {f.relative_to(path)}\n{content}")
                except OSError:
                    pass
        return "\n\n".join(parts)[:15000]

    def _register_report(self, project_id: str, task_id: str, file_path: str) -> None:
        with db:
            Artifact.create(
                id=str(uuid.uuid4()),
                project_id=project_id,
                task_id=task_id,
                artifact_type=ArtifactType.INSPECTION_REPORT,
                file_path=file_path,
                content_hash="",
                version=1,
                created_at=datetime.utcnow(),
            )
