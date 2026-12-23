from dataclasses import dataclass

from .config import ACTIVE_CODES


LABELS = {
    "P": "Часткова тривога",
    "Y": "Жовта тривога",
    "R": "Червона тривога",
    "N": "Відбій тривоги",
}
PRIORITY = {"N": 0, "P": 1, "Y": 2, "R": 3}
SOURCE_CODES = {"starting", "ok", "stale"}


@dataclass(frozen=True)
class Notification:
    city: str
    code: str


class AlertState:
    def __init__(self, subscriptions):
        self.subscriptions = subscriptions
        self.previous = {}
        self.uncertain = set(subscriptions)
        self.source = None
        self.connected = False

    def disconnect(self):
        self.connected = False
        self.source = None

    def apply(self, snapshot):
        self.connected = True
        self.source = snapshot["source"]
        notifications = []
        if self.source != "ok":
            return notifications

        self.uncertain.clear()
        for city, levels in self.subscriptions.items():
            code = snapshot["cities"].get(city)
            if code == " ":
                code = "N"
            if code not in PRIORITY:
                self.uncertain.add(city)
                continue
            previous = self.previous.get(city)
            if previous == code:
                continue
            self.previous[city] = code
            if code in levels or (code == "N" and previous in ACTIVE_CODES):
                notifications.append(Notification(city, code))
        return notifications

    @property
    def icon(self):
        if not self.connected or self.source != "ok":
            return "offline"
        fresh_codes = [code for city, code in self.previous.items() if city not in self.uncertain]
        code = max(fresh_codes, key=PRIORITY.get, default="N")
        if code == "N" and self.uncertain:
            return "unknown"
        return {"N": "gray", "P": "yellow", "Y": "yellow", "R": "red"}[code]

    @property
    def connection_text(self):
        if not self.connected:
            return "Сервер недоступний"
        if self.source == "starting":
            return "Підключено · очікуємо дані"
        if self.source == "stale":
            return "Підключено · дані застаріли"
        return "Підключено"

    def city_text(self, city):
        code = self.previous.get(city)
        if code == "N":
            label = "Тривоги немає"
        else:
            label = LABELS.get(code, "Стан невідомий")
        if self.connected and self.source == "ok" and city in self.uncertain:
            unknown = "Невідомий тип тривоги"
            if code is not None:
                unknown += f" (останній стан: {label})"
            return f"{city}: {unknown}"
        if code is not None and (not self.connected or self.source != "ok" or city in self.uncertain):
            label += " (неактуально)"
        return f"{city}: {label}"

    @property
    def tooltip(self):
        lines = [self.connection_text, *(self.city_text(city) for city in self.subscriptions)]
        return "\n".join(lines)


def validate_snapshot(snapshot):
    if not isinstance(snapshot, dict) or snapshot.get("source") not in SOURCE_CODES:
        raise ValueError("Невідомий формат знімка")
    cities = snapshot.get("cities")
    if not isinstance(cities, dict) or any(not isinstance(code, str) for code in cities.values()):
        raise ValueError("Некоректні стани міст")
    return snapshot
