import asyncio
import json
import logging
import threading
import time

import httpx

from .state import validate_snapshot


READ_TIMEOUT = 25
RECONNECT_SECONDS = 3
logger = logging.getLogger(__name__)


class SSEWorker:
    """Owns the HTTP connection in a cancellable background thread."""

    def __init__(self, server_url, events):
        self.url = server_url.rstrip("/") + "/events"
        self.events = events
        self._stopping = threading.Event()
        self._lock = threading.Lock()
        self._loop = None
        self._task = None
        self.thread = threading.Thread(target=self._run, name="SSE")

    def start(self):
        self.thread.start()

    def stop(self):
        self._stopping.set()
        with self._lock:
            if self._loop is not None:
                self._loop.call_soon_threadsafe(self._task.cancel)

    def _run(self):
        try:
            asyncio.run(self._background())
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.exception("Зупинився мережевий потік")
            self.events.put(("disconnect", None))

    async def _background(self):
        with self._lock:
            self._loop = asyncio.get_running_loop()
            self._task = asyncio.current_task()
        try:
            if self._stopping.is_set():
                return
            timeout = httpx.Timeout(READ_TIMEOUT, connect=5)
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
                while not self._stopping.is_set():
                    try:
                        async with client.stream("GET", self.url) as response:
                            response.raise_for_status()
                            if not response.headers.get("Content-Type", "").startswith("text/event-stream"):
                                raise ValueError("Сервер не повернув SSE")
                            logger.info("SSE підключено до %s", self.url)
                            data = []
                            async for line in response.aiter_lines():
                                if line.startswith("data:"):
                                    data.append(line[5:].removeprefix(" "))
                                elif not line and data:
                                    snapshot = validate_snapshot(json.loads("\n".join(data)))
                                    snapshot["_received_monotonic"] = time.monotonic()
                                    self.events.put(("snapshot", snapshot))
                                    data.clear()
                    except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
                        logger.warning("Потік недоступний: %s", error)
                    if not self._stopping.is_set():
                        self.events.put(("disconnect", None))
                        await asyncio.sleep(RECONNECT_SECONDS)
        finally:
            with self._lock:
                self._loop = None
                self._task = None
