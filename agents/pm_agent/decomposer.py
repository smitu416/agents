"""
Project decomposer: converts raw requirements into a structured task graph
using Claude opus. The PM agent calls this once per new project.
"""
from __future__ import annotations
import json
import re

DECOMPOSE_SYSTEM_PROMPT = """\
You are a senior software project manager AI. Your job is to decompose a software project
requirement into a structured task graph that can be executed by specialized AI agents.

Available agents:
- plan_agent: Creates technical specifications, architecture documents, and task breakdowns
- codegen_agent: Writes source code and tests based on specifications
- inspection_agent: Reviews code quality, runs tests, and checks specification conformance

Rules:
1. ALWAYS start with a plan_agent task to create the specification document
2. codegen_agent tasks MUST depend on the plan task
3. inspection_agent tasks MUST depend on their corresponding codegen tasks
4. Break large features into small, focused codegen tasks (one feature or module per task)
5. Independent modules can be created in parallel (no dependency between them)
6. Each task must have clear acceptance_criteria that inspection_agent can verify

Respond ONLY with a valid JSON object in this exact format:
{
  "tasks": [
    {
      "title": "string (concise task name)",
      "description": "string (detailed instructions for the agent)",
      "assigned_to": "plan_agent|codegen_agent|inspection_agent",
      "depends_on_titles": ["list of task titles this task depends on"],
      "priority": 1-5,
      "acceptance_criteria": ["list of specific, verifiable criteria"]
    }
  ]
}

Do not include markdown fences or any text outside the JSON object.
"""


def build_decompose_prompt(
    project_name: str,
    description: str,
    language: str,
    template: str,
    existing_code_summary: str = "",
) -> str:
    parts = [
        f"Project name: {project_name}",
        f"Language/framework: {language}",
        f"Project template: {template}",
        f"Requirements:\n{description}",
    ]
    if existing_code_summary:
        parts.append(f"Existing codebase summary (do not recreate these):\n{existing_code_summary}")
    return "\n\n".join(parts)


def parse_task_graph(response_text: str) -> list[dict]:
    """
    Parse Claude's JSON task graph response.
    Strips markdown fences if present.
    """
    text = response_text.strip()
    # Remove markdown fences if Claude wrapped the JSON
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    data = json.loads(text)
    tasks = data.get("tasks", [])
    if not isinstance(tasks, list):
        raise ValueError("Expected 'tasks' to be a list")
    return tasks


def resolve_dependencies(tasks: list[dict]) -> dict[str, list[str]]:
    """
    Convert depends_on_titles → depends_on_ids mapping.
    Returns {title: [dependent_titles]} for validation.
    """
    title_set = {t["title"] for t in tasks}
    for task in tasks:
        for dep in task.get("depends_on_titles", []):
            if dep not in title_set:
                raise ValueError(
                    f"Task '{task['title']}' depends on unknown task '{dep}'"
                )
    return {t["title"]: t.get("depends_on_titles", []) for t in tasks}
