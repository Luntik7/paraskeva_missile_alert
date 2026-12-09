import argparse
import json
import sys
import time
from pathlib import Path

import requests


LOCAL_CONFIG = Path(__file__).with_name("client_config.json")
DEFAULT_CONFIG = Path(__file__).with_name("client_config.example.json")
READ_TIMEOUT = 25
RECONNECT_SECONDS = 3
ACTIVE_CODES = {"P", "Y", "R"}
LABELS = {"P": "Часткова тривога", "Y": "Жовта тривога", "R": "Червона тривога"}
SOURCE_MESSAGES = {
    "starting": "Очікуємо дані про тривоги.",
    "stale": "Дані застаріли. Збережено останній відомий стан.",
    "ok": "Джерело даних доступне.",
}


def snapshots(response):
    response.encoding = "utf-8"
    data = []
    for line in response.iter_lines(chunk_size=1, decode_unicode=True):
        if line.startswith("data:"):
            data.append(line.removeprefix("data:").removeprefix(" "))
        elif not line and data:
            yield json.loads("\n".join(data))
            data.clear()


class AlertClient:
    def __init__(self, cities, sound):
        self.subscriptions = cities
        self.sound = sound
        self.previous = {}
        self.source = None

    def handle(self, snapshot):
        source = snapshot["source"]
        city_statuses = snapshot["cities"]
        if source not in SOURCE_MESSAGES or not isinstance(city_statuses, dict):
            raise ValueError("Невідомий формат знімка")
        if source != self.source:
            self.source = source
            print(SOURCE_MESSAGES[source], flush=True)
        if source != "ok":
            return

        for city, levels in self.subscriptions.items():
            code = city_statuses.get(city)
            previous = self.previous.get(city)
            if code == previous:
                continue
            if code in ACTIVE_CODES:
                self.previous[city] = code
                if code in levels:
                    print(f"{city} — {LABELS[code]}", flush=True)
                    if self.sound:
                        print("\a", end="", flush=True)
            elif code == "N":
                self.previous[city] = code
                if previous in ACTIVE_CODES:
                    print(f"{city} — відбій.", flush=True)


def run(config):
    server_url = config["server_url"]
    cities = config["cities"]
    sound = config.get("sound", True)
    if not isinstance(server_url, str) or not server_url.startswith(("http://", "https://")):
        raise ValueError("server_url має починатися з http:// або https://")
    if not isinstance(cities, dict) or not cities or any(
        not isinstance(levels, list) or not levels or not set(levels) <= ACTIVE_CODES
        for levels in cities.values()
    ):
        raise ValueError("cities має містити міста зі списками рівнів P, Y або R")
    if not isinstance(sound, bool):
        raise ValueError("sound має бути true або false")

    url = server_url.rstrip("/") + "/events"
    client = AlertClient(cities, sound)
    while True:
        try:
            with requests.get(url, stream=True, timeout=(5, READ_TIMEOUT)) as response:
                response.raise_for_status()
                if not response.headers.get("Content-Type", "").startswith("text/event-stream"):
                    raise ValueError("Сервер не повернув SSE")
                for snapshot in snapshots(response):
                    client.handle(snapshot)
        except (requests.RequestException, ValueError, KeyError, TypeError) as error:
            print(f"Потік недоступний: {error}", file=sys.stderr, flush=True)
        client.source = None
        print(f"Перепідключення через {RECONNECT_SECONDS} с.", flush=True)
        time.sleep(RECONNECT_SECONDS)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path)
    args = parser.parse_args()
    try:
        config_path = args.config
        if config_path is None:
            config_path = LOCAL_CONFIG if LOCAL_CONFIG.exists() else DEFAULT_CONFIG
        config = json.loads(config_path.read_text(encoding="utf-8-sig"))
        run(config)
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(2, f"Помилка конфігурації: {error}\n")
