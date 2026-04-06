"""
System prompts and helpers for generating technical specifications.
"""
from __future__ import annotations
from pathlib import Path

SPEC_SYSTEM_PROMPT = """\
You are a senior software architect AI. Given a project description and requirements,
produce a comprehensive technical specification document.

The document must include:
1. **Overview**: What the system does and why it exists
2. **Architecture**: High-level component diagram (ASCII art), data flow
3. **Data Models**: Key entities with fields and types
4. **API / Interface Design**: Function signatures, CLI commands, or REST endpoints
5. **File Structure**: Expected directory layout and purpose of each file
6. **Technical Constraints**: Language version, libraries to use, performance requirements
7. **Test Strategy**: What to test and how (unit vs integration)

Format as clean Markdown. Be specific and actionable — a code generator should be able to
implement this without additional clarification.
"""

BREAKDOWN_SYSTEM_PROMPT = """\
You are a technical project manager AI. Given a specification document, produce a structured
task breakdown for a code generator agent.

Each task must:
- Target specific files (list them explicitly)
- Have clear acceptance criteria that an automated inspector can verify
- Be small enough to complete in a single Claude API call

Respond ONLY with valid JSON (no markdown fences):
{
  "tasks": [
    {
      "title": "string",
      "target_files": ["relative/path/to/file.py"],
      "instructions": "string — detailed implementation instructions",
      "acceptance_criteria": ["specific, verifiable criterion"],
      "test_command": "command to run tests for this task"
    }
  ]
}
"""

ARCHITECTURE_SYSTEM_PROMPT = """\
You are a software architect. Given a specification, produce a concise architecture document
with ASCII art diagrams showing:
1. Component interaction diagram
2. Data flow for the main use case
3. Module dependency graph

Format as Markdown with clearly labeled diagrams.
"""


def get_spec_prompt(project_name: str, description: str, language: str,
                    template_hints: str, existing_summary: str) -> str:
    parts = [
        f"# Project: {project_name}",
        f"Language: {language}",
    ]
    if template_hints:
        parts.append(f"Template guidance:\n{template_hints}")
    parts.append(f"Requirements:\n{description}")
    if existing_summary:
        parts.append(f"Existing codebase (extend, do not recreate):\n{existing_summary}")
    return "\n\n".join(parts)


def write_artifact(path: Path, content: str) -> None:
    """Write content to a file, creating parent directories as needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
