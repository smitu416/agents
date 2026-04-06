"""
Flask REST API routes for the human operator interface.
All state mutations go through PM Agent's public methods or DB directly.
"""
from __future__ import annotations
import json
from datetime import datetime
from flask import Blueprint, request, jsonify

from core.database import Project, Task, Artifact, CheckpointRequest, db
from core.cost_tracker import get_project_cost
from core.task_queue import TaskQueue
from core.models import ProjectStatus
from agents.pm_agent.checkpoint import resolve_checkpoint, get_pending_checkpoint

api_bp = Blueprint("api", __name__, url_prefix="/api")

# The PM agent instance is injected at startup
_pm_agent = None


def set_pm_agent(pm) -> None:
    global _pm_agent
    _pm_agent = pm


# ── Projects ──────────────────────────────────────────────────────────────────

@api_bp.route("/project/new", methods=["POST"])
def create_project():
    """
    Create a new project and queue it for PM decomposition.
    Body: {name, description, language?, template?, target_dir?,
           budget_usd?, parallel_tasks?, checkpoints?: {after_plan, after_inspection}}
    """
    data = request.get_json(force=True)
    required = ["name", "description"]
    for field in required:
        if not data.get(field):
            return jsonify({"error": f"'{field}' is required"}), 400

    import asyncio
    import concurrent.futures

    if _pm_agent is None:
        return jsonify({"error": "PM Agent not initialized"}), 503

    # Run the async start_new_project in the background event loop
    future = asyncio.run_coroutine_threadsafe(
        _pm_agent.start_new_project(
            name=data["name"],
            description=data["description"],
            language=data.get("language", "python"),
            template=data.get("template", "generic"),
            target_dir=data.get("target_dir", ""),
            budget_usd=float(data.get("budget_usd", 0)),
            parallel_tasks=int(data.get("parallel_tasks", 2)),
            checkpoint_config=data.get("checkpoints"),
        ),
        _pm_agent._event_loop,
    )
    try:
        project_id = future.result(timeout=10)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    return jsonify({"project_id": project_id}), 201


@api_bp.route("/project/<project_id>/status", methods=["GET"])
def project_status(project_id: str):
    try:
        project = Project.get_by_id(project_id)
    except Project.DoesNotExist:
        return jsonify({"error": "Project not found"}), 404

    tasks = list(Task.select().where(Task.project_id == project_id))
    task_summary = {}
    for t in tasks:
        task_summary[t.status] = task_summary.get(t.status, 0) + 1

    checkpoint = get_pending_checkpoint(project_id)
    checkpoint_data = None
    if checkpoint:
        ctx = checkpoint.get_context()
        checkpoint_data = {
            "id": checkpoint.id,
            "reason": checkpoint.reason,
            "summary": ctx.get("summary", ""),
            "options": ctx.get("options", []),
            "created_at": checkpoint.created_at.isoformat(),
        }

    cost = get_project_cost(project_id)

    return jsonify({
        "id": project.id,
        "name": project.name,
        "status": project.status,
        "language": project.language,
        "template": project.template,
        "target_dir": project.target_dir,
        "tasks": task_summary,
        "pending_checkpoint": checkpoint_data,
        "cost": cost,
        "created_at": project.created_at.isoformat(),
        "updated_at": project.updated_at.isoformat(),
    })


@api_bp.route("/project/<project_id>/tasks", methods=["GET"])
def project_tasks(project_id: str):
    tasks = list(Task.select().where(Task.project_id == project_id)
                 .order_by(Task.priority, Task.created_at))
    return jsonify([{
        "id": t.id,
        "title": t.title,
        "assigned_to": t.assigned_to,
        "status": t.status,
        "priority": t.priority,
        "retry_count": t.retry_count,
        "cost_usd": t.cost_usd,
        "error": t.error,
        "created_at": t.created_at.isoformat(),
        "completed_at": t.completed_at.isoformat() if t.completed_at else None,
    } for t in tasks])


@api_bp.route("/project/<project_id>/artifacts", methods=["GET"])
def project_artifacts(project_id: str):
    artifacts = list(Artifact.select().where(Artifact.project_id == project_id)
                     .order_by(Artifact.created_at))
    return jsonify([{
        "id": a.id,
        "type": a.artifact_type,
        "file_path": a.file_path,
        "version": a.version,
        "created_at": a.created_at.isoformat(),
    } for a in artifacts])


@api_bp.route("/project/<project_id>/cost", methods=["GET"])
def project_cost(project_id: str):
    return jsonify(get_project_cost(project_id))


@api_bp.route("/project/<project_id>/pause", methods=["POST"])
def pause_project(project_id: str):
    with db:
        Project.update(
            status=ProjectStatus.PAUSED,
            updated_at=datetime.utcnow(),
        ).where(Project.id == project_id).execute()
    return jsonify({"status": "paused"})


@api_bp.route("/project/<project_id>/resume", methods=["POST"])
def resume_project(project_id: str):
    with db:
        Project.update(
            status=ProjectStatus.IN_PROGRESS,
            updated_at=datetime.utcnow(),
        ).where(Project.id == project_id).execute()
    return jsonify({"status": "resumed"})


# ── Checkpoints ───────────────────────────────────────────────────────────────

@api_bp.route("/checkpoint/<checkpoint_id>/respond", methods=["POST"])
def respond_to_checkpoint(checkpoint_id: str):
    """
    Human operator approves or rejects a checkpoint.
    Body: {decision: "approved"|"rejected", instructions?: "string"}
    """
    data = request.get_json(force=True)
    decision = data.get("decision")
    if decision not in ("approved", "rejected"):
        return jsonify({"error": "decision must be 'approved' or 'rejected'"}), 400

    try:
        resolve_checkpoint(
            checkpoint_id=checkpoint_id,
            decision=decision,
            instructions=data.get("instructions", ""),
        )
    except Exception as e:
        return jsonify({"error": str(e)}), 404

    # Post response back to PM via message bus
    from core.message_bus import MessageBus
    from core.models import AgentName, MessageType
    try:
        cp = CheckpointRequest.get_by_id(checkpoint_id)
        MessageBus.publish(
            from_agent=AgentName.HUMAN,
            to_agent=AgentName.PM,
            message_type=MessageType.CHECKPOINT_RESPONSE,
            payload={"decision": decision, "instructions": data.get("instructions", "")},
            project_id=cp.project_id,
        )
    except Exception:
        pass

    return jsonify({"status": "ok", "decision": decision})


@api_bp.route("/checkpoint/pending", methods=["GET"])
def list_pending_checkpoints():
    checkpoints = list(
        CheckpointRequest.select()
        .where(CheckpointRequest.status == "pending")
        .order_by(CheckpointRequest.created_at)
    )
    return jsonify([{
        "id": c.id,
        "project_id": c.project_id,
        "reason": c.reason,
        "context": c.get_context(),
        "created_at": c.created_at.isoformat(),
    } for c in checkpoints])


# ── Agents health ─────────────────────────────────────────────────────────────

@api_bp.route("/agents/health", methods=["GET"])
def agents_health():
    from core.database import AgentHeartbeat
    hbs = list(AgentHeartbeat.select())
    now = datetime.utcnow()
    return jsonify([{
        "agent": hb.agent_name,
        "status": hb.status,
        "last_seen_ago_sec": round((now - hb.last_seen).total_seconds(), 1),
        "current_task": hb.current_task_id,
        "loop_count": hb.loop_count,
    } for hb in hbs])
