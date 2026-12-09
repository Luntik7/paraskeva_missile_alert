"""Запуск: python -m pip install msgpack requests, потім python city_alerts.py."""

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import msgpack
import requests


URL = "https://api.alerts.in.ua/v3/alerts/active.mp"
STATUS_URL = "https://api.alerts.in.ua/v2/iot/active_air_raid_alerts.json"
OUTPUT = Path(__file__).with_name("city_alerts.json")
INTERVAL = 15
CITIES = json.loads(Path(__file__).with_name("cities.json").read_text(encoding="utf-8-sig"))
CITY_BY_UID = {uid: city for city, uid in CITIES.items() if uid is not None}


def decode_snapshot(body):
    data = msgpack.unpackb(body, raw=False, strict_map_key=False)
    alerts = data["alerts"]
    if not isinstance(alerts, list):
        raise ValueError("Невідомий формат alerts")
    statuses = dict.fromkeys(CITIES, " ")
    for row in alerts:
        kind, uid = row["t"], int(row["luid"])
        name = (row.get("n") or "").strip().removeprefix("м.").strip()
        city = CITY_BY_UID.get(uid, name if kind == "c" else None)
        if city not in statuses or row.get("virtual") or statuses[city] == "R":
            continue

        # The map assigns warning levels only to air-raid records (at=0 or omitted).
        if row.get("at", 0) == 0:
            level = row.get("alert_level") or ("yellow" if row.get("al") == 1 else "red")
            statuses[city] = "Y" if level == "yellow" else "R"
        elif statuses[city] == " ":
            statuses[city] = "?"
    updated = datetime.fromtimestamp(data["meta"]["last_updated_at"] / 1000, timezone.utc)
    return statuses, updated


def save(statuses, path=OUTPUT):
    temporary = path.with_suffix(".tmp")
    text = json.dumps(statuses, ensure_ascii=False, indent=2) + "\n"
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def read_snapshot(path):
    body = path.read_bytes()
    if body.removeprefix(b"\xef\xbb\xbf").startswith(b"00000000:"):
        decoded = bytearray()
        for line in body.decode("utf-8-sig").splitlines():
            if not line.strip():
                continue
            address, sep, rest = line.partition(": ")
            if not sep or int(address, 16) != len(decoded):
                raise ValueError("Пошкоджений hex-дамп")
            hex_column = re.split(r"\s{2,}", rest.strip(), maxsplit=1)[0]
            decoded.extend(bytes.fromhex(hex_column))
        body = bytes(decoded)
    return decode_snapshot(body)


def decode_statuses(statuses):
    if not isinstance(statuses, str) or not statuses or set(statuses) - set("NPYR "):
        raise ValueError("Невідомий формат статусів тривоги")
    return {
        city: statuses[uid] if isinstance(uid, int) and 0 <= uid < len(statuses) else " "
        for city, uid in CITIES.items()
    }


def fetch_snapshot(token, last_modified):
    url = STATUS_URL if token else URL
    headers = {"If-Modified-Since": last_modified} if last_modified else {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with requests.get(url, headers=headers, timeout=10) as response:
        response.raise_for_status()
        if response.status_code == 304:
            return None, last_modified
        if response.status_code != 200:
            raise ValueError(f"Неочікувана відповідь HTTP {response.status_code}")
        if token:
            snapshot = decode_statuses(response.json()), datetime.now(timezone.utc)
        else:
            snapshot = decode_snapshot(response.content)
        return snapshot, response.headers.get("Last-Modified")


def main():
    token = os.getenv("ALERTS_IN_UA_TOKEN")
    last_modified = None
    snapshot = None
    while True:
        try:
            incoming, last_modified = fetch_snapshot(token, last_modified)
            snapshot = incoming or snapshot
            if snapshot is None:
                raise ValueError("Джерело повернуло 304 до першого знімка")
            statuses, updated = snapshot
            save(statuses)
            print("Перевірено:", datetime.now().isoformat(timespec="seconds"),
                  "| Отримано статуси:" if token else "| Оновлення джерела:",
                  updated.isoformat(), flush=True)
        except (requests.RequestException, OSError, ValueError, KeyError, TypeError, OverflowError,
                msgpack.UnpackException) as error:
            save(dict.fromkeys(CITIES, " "))
            print(f"Помилка: {error}", file=sys.stderr, flush=True)
            if isinstance(error, requests.HTTPError) and error.response.status_code in (401, 403):
                sys.exit("Сервер відмовив у доступі. Опитування зупинено.")
        time.sleep(INTERVAL)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--snapshot", type=Path, help="Файл .mp або текстовий hex-дамп")
    args = parser.parse_args()
    try:
        if args.snapshot:
            statuses, updated = read_snapshot(args.snapshot)
            output = OUTPUT.with_name("city_alerts_snapshot.json")
            save(statuses, output)
            print(output, updated.isoformat())
        else:
            main()
    except KeyboardInterrupt:
        pass
