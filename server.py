import asyncio
import json
import logging
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone

import msgpack
import requests
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

from city_alerts import CITIES, INTERVAL, fetch_snapshot
from scheduled_events import EVENTS_FILE, watch_schedule


HEARTBEAT_SECONDS = 10
logger = logging.getLogger(__name__)


class AlertState:
    def __init__(self):
        self.snapshot = {
            "cities": dict.fromkeys(CITIES, " "),
            "source": "starting",
            "checked_at": None,
        }
        self.changed = asyncio.Event()
        self.scheduled = ()

    def notify_change(self):
        self.changed.set()
        self.changed = asyncio.Event()

    def publish_scheduled(self, active):
        if active != self.scheduled:
            self.scheduled = active
            self.notify_change()

    def current_snapshot(self):
        now = datetime.now(timezone.utc)
        events = [payload for item in self.scheduled if (payload := item.payload(now)) is not None]
        return {**self.snapshot, "scheduled_events": events}

    def publish(self, cities, source, checked_at):
        previous = self.snapshot
        self.snapshot = {"cities": cities, "source": source, "checked_at": checked_at}
        if cities != previous["cities"] or source != previous["source"]:
            self.notify_change()

    async def stream(self):
        while True:
            # Capture the event before yielding so updates during a send wake this client.
            changed = self.changed
            payload = json.dumps(self.current_snapshot(), ensure_ascii=False)
            yield f"event: snapshot\ndata: {payload}\n\n"
            with suppress(TimeoutError):
                await asyncio.wait_for(changed.wait(), HEARTBEAT_SECONDS)


async def poll_alerts(state):
    last_modified = None
    while True:
        previous = state.snapshot
        try:
            incoming, last_modified = await asyncio.to_thread(fetch_snapshot, last_modified)
            if incoming is None and previous["checked_at"] is None:
                raise ValueError("Джерело повернуло 304 до першого знімка")
        except (requests.RequestException, msgpack.UnpackException, KeyError, ValueError,
                TypeError, OverflowError) as error:
            state.publish(previous["cities"], "stale", previous["checked_at"])
            logger.warning("Не вдалося оновити стан тривог (%s)", type(error).__name__)
        else:
            cities = incoming[0] if incoming is not None else previous["cities"]
            state.publish(cities, "ok", datetime.now(timezone.utc).isoformat())
        await asyncio.sleep(INTERVAL)


@asynccontextmanager
async def lifespan(app):
    app.state.alerts = AlertState()
    tasks = [asyncio.create_task(poll_alerts(app.state.alerts)),
             asyncio.create_task(watch_schedule(app.state.alerts, EVENTS_FILE))]
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task


app = FastAPI(lifespan=lifespan)


@app.get("/status")
async def status(request: Request):
    return request.app.state.alerts.current_snapshot()


@app.get("/events", response_class=StreamingResponse)
async def events(request: Request):
    return StreamingResponse(
        request.app.state.alerts.stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache"},
    )
