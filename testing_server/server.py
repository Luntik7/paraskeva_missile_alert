import asyncio
import json
import logging
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import StreamingResponse

from server import AlertState, events, status
from scheduled_events import watch_schedule


STATUS_FILE = Path(__file__).with_name("status.json")
EVENTS_FILE = Path(__file__).with_name("events.json")
SOURCE_CODES = {"starting", "ok", "stale"}
logger = logging.getLogger(__name__)


def refresh(state: AlertState):
    previous = state.snapshot
    try:
        snapshot = json.loads(STATUS_FILE.read_text(encoding="utf-8-sig"))
        cities = snapshot["cities"]
        source = snapshot.get("source", "ok")
        # Unknown strings (including an empty code) are valid test scenarios.
        # Do not mark the whole source stale because a city has an unknown code.
        if not isinstance(cities, dict) or any(not isinstance(code, str) for code in cities.values()):
            raise ValueError("cities має містити рядкові коди станів")
        if source not in SOURCE_CODES:
            raise ValueError("source має бути starting, ok або stale")
    except (OSError, ValueError, KeyError, TypeError) as error:
        if previous["source"] != "stale":
            logger.warning("Помилка читання тестового стану: %s", error)
        state.publish(previous["cities"], "stale", previous["checked_at"])
        return

    checked_at = datetime.now(timezone.utc).isoformat() if source == "ok" else previous["checked_at"]
    state.publish(cities, source, checked_at)


async def watch_file(state: AlertState):
    while True:
        await asyncio.sleep(1)
        refresh(state)


@asynccontextmanager
async def lifespan(app: FastAPI):
    state = app.state.alerts = AlertState()
    refresh(state)
    tasks = [asyncio.create_task(watch_file(state)), asyncio.create_task(watch_schedule(state, EVENTS_FILE))]
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task


app = FastAPI(title="Paraskeva Missile Alert — тест", lifespan=lifespan)
app.add_api_route("/status", status, methods=["GET"])
app.add_api_route("/events", events, methods=["GET"], response_class=StreamingResponse)
