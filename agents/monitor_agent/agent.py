"""
Monitoring Agent: watches system health, detects anomalies, streams dashboard.
Runs on its own schedule (10s interval) independent of the task queue.
"""
from __future__ import annotations
import asyncio
import json
import logging
from datetime import datetime, timedelta

from core.config import (
    MODEL_MONITOR, MONITOR_POLL_INTERVAL_SEC,
    HEARTBEAT_TIMEOUT_SEC, TASK_STALE_TIMEOUT_SEC,
    WORKSPACE_DIR,
)
from core.cost_tracker import get_project_cost
from core.database import AgentHeartbeat, Task, Project, db
from core.message_bus import MessageBus
from core.models import AgentName, MessageType, AlertSeverity

from agents.base_agent import BaseAgent

logger = logging.getLogger(__name__)


class MonitoringAgent(BaseAgent):
    name = AgentName.MONITOR
    model = MODEL_MONITOR

    def __init__(self) -> None:
        super().__init__()
        self._dashboard_clients: set = set()
        self._last_state: dict = {}

    async def run(self) -> None:
        """
        Override run: Monitor runs on its own 10s schedule,
        does not claim tasks from the queue.
        """
        self._register_heartbeat()
        self._log("INFO", "Monitor Agent started")

        # Start WebSocket dashboard server in background
        dashboard_task = asyncio.create_task(self._start_dashboard())

        while True:
            try:
                await self._send_heartbeat()
                state = await asyncio.to_thread(self._collect_state)
                alerts = await self._analyze_state(state)
                for alert in alerts:
                    await self._post_alert(alert)
                await self._broadcast_dashboard(state)
                self._last_state = state
                self._loop_count += 1
            except asyncio.CancelledError:
                dashboard_task.cancel()
                self._log("INFO", "Monitor Agent shutting down")
                break
            except Exception as e:
                self._log("ERROR", f"Monitor error: {e}")

            await asyncio.sleep(MONITOR_POLL_INTERVAL_SEC)

    async def process_message(self, message) -> None:
        pass  # Monitor does not process messages

    async def process_task(self, task) -> None:
        pass  # Monitor does not claim tasks

    def _collect_state(self) -> dict:
        """Gather current system state from DB."""
        now = datetime.utcnow()
        timeout = timedelta(seconds=HEARTBEAT_TIMEOUT_SEC)

        agents = {}
        for hb in AgentHeartbeat.select():
            age_sec = (now - hb.last_seen).total_seconds()
            agents[hb.agent_name] = {
                "status": hb.status,
                "last_seen_ago_sec": round(age_sec, 1),
                "current_task": hb.current_task_id,
                "loop_count": hb.loop_count,
                "dead": age_sec > HEARTBEAT_TIMEOUT_SEC and hb.status != "idle",
            }

        projects = []
        for p in Project.select():
            task_counts = {}
            for row in (
                Task.select(Task.status)
                .where(Task.project_id == p.id)
            ):
                task_counts[row.status] = task_counts.get(row.status, 0) + 1

            cost = get_project_cost(p.id)
            projects.append({
                "id": p.id,
                "name": p.name,
                "status": p.status,
                "tasks": task_counts,
                "cost_usd": cost["total_usd"],
                "budget_usd": p.budget_usd,
            })

        stale_cutoff = now - timedelta(seconds=TASK_STALE_TIMEOUT_SEC)
        stale_tasks = list(
            Task.select()
            .where(Task.status == "in_progress", Task.claimed_at < stale_cutoff)
        )

        return {
            "ts": now.isoformat(),
            "agents": agents,
            "projects": projects,
            "stale_tasks": [{"id": t.id, "title": t.title} for t in stale_tasks],
        }

    async def _analyze_state(self, state: dict) -> list[dict]:
        """Identify issues and return list of alert payloads."""
        alerts = []

        # Dead agents
        for agent_name, info in state["agents"].items():
            if info["dead"]:
                alerts.append({
                    "severity": AlertSeverity.CRITICAL,
                    "metric": "agent_heartbeat",
                    "value": info["last_seen_ago_sec"],
                    "threshold": HEARTBEAT_TIMEOUT_SEC,
                    "message": f"Agent '{agent_name}' has not sent a heartbeat in {info['last_seen_ago_sec']:.0f}s",
                    "project_id": None,
                })

        # Stale tasks
        for t in state["stale_tasks"]:
            alerts.append({
                "severity": AlertSeverity.WARNING,
                "metric": "task_stale",
                "value": t["id"],
                "threshold": TASK_STALE_TIMEOUT_SEC,
                "message": f"Task '{t['title']}' has been in_progress for over {TASK_STALE_TIMEOUT_SEC/60:.0f} minutes",
                "project_id": None,
            })

        # Budget approaching limit
        for p in state["projects"]:
            if p["budget_usd"] > 0 and p["cost_usd"] >= p["budget_usd"] * 0.9:
                alerts.append({
                    "severity": AlertSeverity.WARNING,
                    "metric": "budget_usage",
                    "value": p["cost_usd"],
                    "threshold": p["budget_usd"],
                    "message": f"Project '{p['name']}' is at {p['cost_usd']:.2f}/{p['budget_usd']:.2f} USD (≥90%)",
                    "project_id": p["id"],
                })

        return alerts

    async def _post_alert(self, alert: dict) -> None:
        project_id = alert.pop("project_id", None) or "system"
        self._log("WARNING" if alert["severity"] != AlertSeverity.CRITICAL else "ERROR",
                  alert["message"])
        self._bus.publish(
            from_agent=self.name,
            to_agent=AgentName.PM,
            message_type=MessageType.ALERT,
            payload=alert,
            project_id=project_id,
        )

    async def _broadcast_dashboard(self, state: dict) -> None:
        """Send state to all connected WebSocket dashboard clients."""
        if not self._dashboard_clients:
            return
        msg = json.dumps(state, ensure_ascii=False, default=str)
        dead_clients = set()
        for ws in self._dashboard_clients:
            try:
                await ws.send(msg)
            except Exception:
                dead_clients.add(ws)
        self._dashboard_clients -= dead_clients

    async def _start_dashboard(self) -> None:
        """Start WebSocket server for the monitoring dashboard."""
        try:
            import websockets
            from core.config import DASHBOARD_PORT

            async def handler(websocket, path=""):
                self._dashboard_clients.add(websocket)
                try:
                    if self._last_state:
                        await websocket.send(json.dumps(self._last_state, default=str))
                    await websocket.wait_closed()
                finally:
                    self._dashboard_clients.discard(websocket)

            async with websockets.serve(handler, "127.0.0.1", DASHBOARD_PORT):
                self._log("INFO", f"Dashboard WebSocket listening on ws://127.0.0.1:{DASHBOARD_PORT}")
                await asyncio.Future()  # run forever
        except ImportError:
            self._log("WARNING", "websockets package not installed; dashboard disabled")
        except Exception as e:
            self._log("ERROR", f"Dashboard server error: {e}")
