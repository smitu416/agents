"""
CLI entry point for using the agent system from other projects.
Install with: pip install -e /Users/shosaku/agents
Then run from any directory: agents run --requirements "..."
"""
from __future__ import annotations
import argparse
import json
import os
import sys
import time
from pathlib import Path

import requests

DEFAULT_API = "http://127.0.0.1:8080"


def cmd_run(args: argparse.Namespace) -> None:
    """Start a new project on the running agent system."""
    # Load agents.yaml from current dir if present
    config = _load_agents_yaml(args.config)

    payload = {
        "name": args.name or config.get("project_name", Path.cwd().name),
        "description": args.requirements,
        "language": args.language or config.get("language", "python"),
        "template": args.template or config.get("template", "generic"),
        "target_dir": args.target_dir or config.get("target_dir", ""),
        "budget_usd": args.budget or config.get("budget_usd", 0),
        "parallel_tasks": args.parallel or config.get("parallel_tasks", 2),
        "checkpoints": config.get("checkpoints"),
    }
    if payload["target_dir"] == ".":
        payload["target_dir"] = str(Path.cwd())

    api = args.api or DEFAULT_API
    try:
        resp = requests.post(f"{api}/api/project/new", json=payload, timeout=15)
        resp.raise_for_status()
    except requests.ConnectionError:
        print(f"Error: Could not connect to agent system at {api}")
        print("Start the system with: python /Users/shosaku/agents/run.py")
        sys.exit(1)

    data = resp.json()
    project_id = data["project_id"]
    print(f"Project created: {project_id}")
    print(f"Monitor: {api}/api/project/{project_id}/status")

    if args.wait:
        _wait_for_completion(api, project_id)


def cmd_status(args: argparse.Namespace) -> None:
    """Show status of a project."""
    api = args.api or DEFAULT_API
    resp = requests.get(f"{api}/api/project/{args.project_id}/status", timeout=10)
    if resp.status_code == 404:
        print(f"Project {args.project_id} not found")
        sys.exit(1)
    data = resp.json()
    print(json.dumps(data, indent=2, ensure_ascii=False))


def cmd_approve(args: argparse.Namespace) -> None:
    """Approve a pending checkpoint."""
    api = args.api or DEFAULT_API
    payload = {
        "decision": "approved",
        "instructions": args.instructions or "",
    }
    resp = requests.post(f"{api}/api/checkpoint/{args.checkpoint_id}/respond",
                         json=payload, timeout=10)
    resp.raise_for_status()
    print(f"Checkpoint {args.checkpoint_id} approved")


def cmd_reject(args: argparse.Namespace) -> None:
    """Reject a pending checkpoint."""
    api = args.api or DEFAULT_API
    payload = {
        "decision": "rejected",
        "instructions": args.instructions or "",
    }
    resp = requests.post(f"{api}/api/checkpoint/{args.checkpoint_id}/respond",
                         json=payload, timeout=10)
    resp.raise_for_status()
    print(f"Checkpoint {args.checkpoint_id} rejected")


def cmd_checkpoints(args: argparse.Namespace) -> None:
    """List pending checkpoints."""
    api = args.api or DEFAULT_API
    resp = requests.get(f"{api}/api/checkpoint/pending", timeout=10)
    data = resp.json()
    if not data:
        print("No pending checkpoints")
        return
    for cp in data:
        print(f"\nCheckpoint: {cp['id']}")
        print(f"  Project: {cp['project_id']}")
        print(f"  Reason:  {cp['reason']}")
        print(f"  Summary: {cp['context'].get('summary', '')}")
        print(f"  Options: {cp['context'].get('options', [])}")


def cmd_health(args: argparse.Namespace) -> None:
    """Show agent health status."""
    api = args.api or DEFAULT_API
    resp = requests.get(f"{api}/api/agents/health", timeout=10)
    data = resp.json()
    for agent in data:
        status_icon = "✓" if agent["last_seen_ago_sec"] < 60 else "✗"
        print(f"{status_icon} {agent['agent']}: {agent['status']} "
              f"(last seen {agent['last_seen_ago_sec']:.0f}s ago)")


def _wait_for_completion(api: str, project_id: str) -> None:
    """Poll until project is done or failed, handling checkpoints interactively."""
    print("Waiting for completion (Ctrl+C to stop)...")
    try:
        while True:
            resp = requests.get(f"{api}/api/project/{project_id}/status", timeout=10)
            data = resp.json()
            status = data.get("status")
            tasks = data.get("tasks", {})
            cp = data.get("pending_checkpoint")

            print(f"\r  Status: {status} | Tasks: {tasks}", end="", flush=True)

            if cp:
                print(f"\n\nCheckpoint: {cp['reason']}")
                print(f"Summary: {cp['summary']}")
                print(f"Options: {cp['options']}")
                decision = input("Decision (approve/reject): ").strip().lower()
                if decision in ("approve", "approved"):
                    requests.post(f"{api}/api/checkpoint/{cp['id']}/respond",
                                  json={"decision": "approved"})
                else:
                    requests.post(f"{api}/api/checkpoint/{cp['id']}/respond",
                                  json={"decision": "rejected"})

            if status in ("done", "failed"):
                print(f"\nProject {status}!")
                cost = data.get("cost", {})
                print(f"Total cost: ${cost.get('total_usd', 0):.4f} USD")
                break

            time.sleep(5)
    except KeyboardInterrupt:
        print("\nStopped waiting (project still running)")


def _load_agents_yaml(config_path: str | None) -> dict:
    import yaml  # type: ignore
    paths = [config_path, "agents.yaml", ".agents.yaml"]
    for p in paths:
        if p and Path(p).exists():
            try:
                return yaml.safe_load(Path(p).read_text()) or {}
            except Exception:
                pass
    return {}


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="agents",
        description="Multi-agent autonomous development system",
    )
    parser.add_argument("--api", default=DEFAULT_API, help="Agent system API URL")
    sub = parser.add_subparsers(dest="command", required=True)

    # run
    p_run = sub.add_parser("run", help="Start a new project")
    p_run.add_argument("--requirements", "-r", required=True, help="Project requirements")
    p_run.add_argument("--name", "-n", help="Project name")
    p_run.add_argument("--language", "-l", help="Language (python/nodejs/go/generic)")
    p_run.add_argument("--template", "-t", help="Template (python_library/web_api/cli_tool/generic)")
    p_run.add_argument("--target-dir", "-d", help="Target directory for generated code")
    p_run.add_argument("--budget", "-b", type=float, help="API cost budget in USD")
    p_run.add_argument("--parallel", "-p", type=int, help="Max parallel tasks")
    p_run.add_argument("--wait", "-w", action="store_true", help="Wait for completion")
    p_run.add_argument("--config", "-c", help="Path to agents.yaml config file")

    # status
    p_status = sub.add_parser("status", help="Show project status")
    p_status.add_argument("project_id")

    # approve / reject
    p_approve = sub.add_parser("approve", help="Approve a checkpoint")
    p_approve.add_argument("checkpoint_id")
    p_approve.add_argument("--instructions", "-i", help="Optional instructions")

    p_reject = sub.add_parser("reject", help="Reject a checkpoint")
    p_reject.add_argument("checkpoint_id")
    p_reject.add_argument("--instructions", "-i", help="Optional instructions")

    # checkpoints
    sub.add_parser("checkpoints", help="List pending checkpoints")

    # health
    sub.add_parser("health", help="Show agent health")

    args = parser.parse_args()
    commands = {
        "run": cmd_run,
        "status": cmd_status,
        "approve": cmd_approve,
        "reject": cmd_reject,
        "checkpoints": cmd_checkpoints,
        "health": cmd_health,
    }
    commands[args.command](args)


if __name__ == "__main__":
    main()
