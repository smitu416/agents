"""
Code extraction and file writing for the CodeGen agent.
Parses Claude's structured response and writes files to the target directory.
"""
from __future__ import annotations
import re
import shutil
from pathlib import Path

from core.exceptions import CodeParseError

# Convention: Claude wraps each file with this header
FILE_BLOCK_PATTERN = re.compile(
    r"##\s*File:\s*([^\n]+)\n```[a-zA-Z0-9_]*\n(.*?)```",
    re.DOTALL,
)


def extract_files(response_text: str) -> list[tuple[str, str]]:
    """
    Parse Claude's code block response into (relative_path, content) tuples.
    Expected format in the response:
        ## File: path/to/file.py
        ```python
        <code>
        ```
    Raises CodeParseError if no file blocks found.
    """
    matches = FILE_BLOCK_PATTERN.findall(response_text)
    if not matches:
        raise CodeParseError(
            "No '## File: ...' blocks found in response. "
            "Ensure the prompt instructs Claude to use this format."
        )
    return [(path.strip(), content.strip()) for path, content in matches]


def write_files(
    files: list[tuple[str, str]],
    target_dir: str,
    backup_dir: str | None = None,
) -> list[str]:
    """
    Write extracted files to target_dir.
    If backup_dir is given, back up existing files before overwriting.
    Returns list of absolute paths written.
    """
    base = Path(target_dir)
    written = []
    for rel_path, content in files:
        abs_path = base / rel_path
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        # Backup existing file before overwrite
        if backup_dir and abs_path.exists():
            backup = Path(backup_dir) / rel_path
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(abs_path, backup)
        abs_path.write_text(content, encoding="utf-8")
        written.append(str(abs_path))
    return written
