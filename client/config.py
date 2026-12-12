import json
import sys
from dataclasses import dataclass
from pathlib import Path


PACKAGE_DIR = Path(__file__).resolve().parent
INSTALL_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else PACKAGE_DIR
ACTIVE_CODES = {"P", "Y", "R"}


@dataclass(frozen=True)
class Config:
    server_url: str
    cities: dict[str, list[str]]
    sound: bool


def load_config(path: Path | None = None) -> Config:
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
    server_url, cities = data["server_url"], data["cities"]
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
    return Config(server_url, cities, sound)


def asset_path(*parts: str) -> Path:
    external = INSTALL_DIR.joinpath("assets", *parts)
    if external.is_file():
        return external
    return PACKAGE_DIR.joinpath("assets", *parts)
