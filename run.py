"""
Entry point: launches all 5 agents and the Flask API server.
Usage: python run.py
"""
from __future__ import annotations
import asyncio
import logging
import os
import threading
from pathlib import Path

# Ensure agents/ root is on sys.path regardless of where run.py is called from
import sys
sys.path.insert(0, str(Path(__file__).parent))

from dotenv import load_dotenv
load_dotenv()

from core.config import API_HOST, API_PORT
from core.database import init_database
from agents.pm_agent import ProjectManagerAgent
from agents.plan_agent import PlanCreationAgent
from agents.codegen_agent import ProgramGenerationAgent
from agents.inspection_agent import InspectionAgent
from agents.monitor_agent import MonitoringAgent
from api.server import run_server

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
)
logger = logging.getLogger("run")


async def main() -> None:
    # 1. Initialize database
    init_database()
    logger.info("Database initialized")

    # 2. Create agent instances
    pm = ProjectManagerAgent()

    # 3. Store the event loop reference in PM so the HTTP API can submit coroutines
    pm._event_loop = asyncio.get_event_loop()

    # 4. Start Flask API in a daemon thread
    api_thread = threading.Thread(
        target=run_server,
        kwargs={"pm_agent": pm, "host": API_HOST, "port": API_PORT},
        daemon=True,
        name="api-server",
    )
    api_thread.start()
    logger.info(f"REST API listening on http://{API_HOST}:{API_PORT}")

    # 5. Launch all 5 agents as concurrent asyncio tasks
    try:
        async with asyncio.TaskGroup() as tg:
            tg.create_task(pm.run(), name="pm_agent")
            tg.create_task(PlanCreationAgent().run(), name="plan_agent")
            tg.create_task(ProgramGenerationAgent().run(), name="codegen_agent")
            tg.create_task(InspectionAgent().run(), name="inspection_agent")
            tg.create_task(MonitoringAgent().run(), name="monitor_agent")
    except* KeyboardInterrupt:
        logger.info("Shutting down (KeyboardInterrupt)")
    except* Exception as eg:
        for exc in eg.exceptions:
            logger.error(f"Agent error: {exc}")


if __name__ == "__main__":
    asyncio.run(main())
