"""
Claude API cost tracking.
Records token usage per agent call and enforces project budget limits.
"""
from __future__ import annotations
import uuid
from datetime import datetime

from .config import estimate_cost_usd
from .database import CostLedger, Project, db
from .exceptions import BudgetExceededError


def record_usage(
    project_id: str,
    agent: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    task_id: str | None = None,
) -> float:
    """
    Record a Claude API call to the cost ledger.
    Returns the USD cost of this call.
    Raises BudgetExceededError if the project budget is now exceeded.
    """
    usd = estimate_cost_usd(model, input_tokens, output_tokens)
    with db:
        CostLedger.create(
            id=str(uuid.uuid4()),
            project_id=project_id,
            task_id=task_id,
            agent=agent,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            usd=usd,
            created_at=datetime.utcnow(),
        )
    _check_budget(project_id)
    return usd


def get_project_cost(project_id: str) -> dict:
    """Return total and per-agent cost breakdown for a project."""
    rows = (
        CostLedger
        .select()
        .where(CostLedger.project_id == project_id)
    )
    total_usd = 0.0
    total_input = 0
    total_output = 0
    by_agent: dict[str, float] = {}
    for row in rows:
        total_usd += row.usd
        total_input += row.input_tokens
        total_output += row.output_tokens
        by_agent[row.agent] = by_agent.get(row.agent, 0.0) + row.usd

    return {
        "total_usd": round(total_usd, 4),
        "total_input_tokens": total_input,
        "total_output_tokens": total_output,
        "by_agent": {k: round(v, 4) for k, v in by_agent.items()},
    }


def _check_budget(project_id: str) -> None:
    """Raise BudgetExceededError if the project has exceeded its budget."""
    try:
        project = Project.get_by_id(project_id)
    except Project.DoesNotExist:
        return
    if project.budget_usd <= 0:
        return  # No limit set
    cost = get_project_cost(project_id)
    if cost["total_usd"] >= project.budget_usd:
        raise BudgetExceededError(
            f"Project '{project.name}' budget of ${project.budget_usd:.2f} exceeded. "
            f"Current spend: ${cost['total_usd']:.4f}"
        )
