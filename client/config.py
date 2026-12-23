import json
import ipaddress
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path


PACKAGE_DIR = Path(__file__).resolve().parent
INSTALL_DIR = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
               else Path(os.environ.get("PARASKEVA_INSTALL_DIR", PACKAGE_DIR)).resolve())
ACTIVE_CODES = {"P", "Y", "R"}


@dataclass(frozen=True)
class DuckingConfig:
    enabled: bool = True
    remaining_percent: int = 15
    minimum_percent: int = 10


@dataclass(frozen=True)
class Config:
    server_url: str
    cities: dict[str, list[str]]
    sound: bool
    audio_ducking: DuckingConfig = DuckingConfig()


def load_server_url(path: Path) -> str:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    host, port = data["host"], data["port"]
    scheme = data.get("scheme", "http")
    if not isinstance(host, str) or not host or host != host.strip():
        raise ValueError("server_config.json: host має містити IP або DNS-ім'я")
    try:
        address = ipaddress.ip_address(host)
        host = f"[{address}]" if address.version == 6 else str(address)
    except ValueError:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", host):
            raise ValueError("server_config.json: host має містити IP або DNS-ім'я") from None
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("server_config.json: port має бути числом від 1 до 65535")
    if scheme not in ("http", "https"):
        raise ValueError("server_config.json: scheme має бути http або https")
    return f"{scheme}://{host}:{port}"


def load_config(path: Path | None = None) -> Config:
    explicit = path is not None
    if path is None:
        local = INSTALL_DIR / "client_config.json"
        legacy = PACKAGE_DIR.parent / "client_config.json"
        if local.exists():
            path = local
        elif not getattr(sys, "frozen", False) and legacy.exists():
            path = legacy
        else:
            path = PACKAGE_DIR / "client_config.example.json"
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    cities = data["cities"]
    # Keep the old explicit test configuration working. Otherwise the separate
    # connection file takes precedence over a legacy inline URL.
    server_url = data.get("server_url")
    if not (explicit and "server_url" in data):
        candidates = [INSTALL_DIR / "server_config.json"]
        if explicit:
            candidates.insert(0, path.resolve().parent / "server_config.json")
        connection = next((p for p in candidates if p.is_file()), None)
        if connection is not None:
            server_url = load_server_url(connection)
        elif "server_url" not in data:
            server_url = load_server_url(PACKAGE_DIR / "server_config.example.json")
    sound = data.get("sound", True)
    if not isinstance(server_url, str) or not server_url.startswith(("http://", "https://")):
        raise ValueError("server_url має починатися з http:// або https://")
    if not isinstance(cities, dict) or not cities or any(
        not isinstance(levels, list) or not levels or not set(levels) <= ACTIVE_CODES
        for levels in cities.values()
    ):
        raise ValueError("cities має містити міста зі списками рівнів P, Y або R")
    if not isinstance(sound, bool):
        raise ValueError("sound має бути true або false")
    ducking = data.get("audio_ducking", {})
    if not isinstance(ducking, dict):
        raise ValueError("audio_ducking має бути об’єктом")
    defaults = DuckingConfig()
    enabled = ducking.get("enabled", defaults.enabled)
    remaining = ducking.get("remaining_percent", defaults.remaining_percent)
    minimum = ducking.get("minimum_percent", defaults.minimum_percent)
    if type(enabled) is not bool:
        raise ValueError("audio_ducking.enabled має бути true або false")
    for key, value in (("remaining_percent", remaining), ("minimum_percent", minimum)):
        if type(value) is not int or not 0 <= value <= 100:
            raise ValueError(f"audio_ducking.{key} має бути цілим числом від 0 до 100")
    return Config(server_url, cities, sound, DuckingConfig(enabled, remaining, minimum))


def asset_path(*parts: str) -> Path:
    external = INSTALL_DIR.joinpath("assets", *parts)
    if external.is_file():
        return external
    return PACKAGE_DIR.joinpath("assets", *parts)
