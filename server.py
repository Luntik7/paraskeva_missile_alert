import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone

import msgpack
import requests
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

from city_alerts import CITIES, INTERVAL, fetch_snapshot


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

    def publish(self, cities, source, checked_at):
        previous = self.snapshot
        self.snapshot = {"cities": cities, "source": source, "checked_at": checked_at}
        if cities != previous["cities"] or source != previous["source"]:
            self.changed.set()
            self.changed = asyncio.Event()

    async def stream(self):
        while True:
            # Capture the event before yielding so updates during a send wake this client.
            changed = self.changed
            payload = json.dumps(self.snapshot, ensure_ascii=False)
            yield f"event: snapshot\ndata: {payload}\n\n"
            with suppress(TimeoutError):
                await asyncio.wait_for(changed.wait(), HEARTBEAT_SECONDS)


async def poll_alerts(state):
    token = os.getenv("ALERTS_IN_UA_TOKEN")
    last_modified = None
    while True:
        previous = state.snapshot
        try:
            incoming, last_modified = await asyncio.to_thread(fetch_snapshot, token, last_modified)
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
    task = asyncio.create_task(poll_alerts(app.state.alerts))
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(lifespan=lifespan)


@app.get("/status")
async def status(request: Request):
    return request.app.state.alerts.snapshot


@app.get("/events", response_class=StreamingResponse)
async def events(request: Request):
    return StreamingResponse(
        request.app.state.alerts.stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache"},
    )
