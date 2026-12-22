"""Стан OLX-вотчера: що вже оцінено (окремо для кожного пошуку) і що вже надіслано. Файл окремий від shafa (state.json)."""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

SEEN_DAYS = 21
SENT_DAYS = 30


def _now_ts() -> float:
    return dt.datetime.now(dt.timezone.utc).timestamp()


class State:
    def __init__(self, path: str | Path | None):
        self.path = Path(path) if path else None
        self.data: dict = {"ready": [], "seen": {}, "sent": {}}
        if self.path and self.path.exists():
            self.data.update(json.loads(self.path.read_text(encoding="utf-8")))

    # пошук уже «прогрітий»: перший прохід лише запам'ятовує оголошення, без спаму
    def ready(self, search: str) -> bool:
        return search in self.data["ready"]

    def set_ready(self, search: str) -> None:
        if search not in self.data["ready"]:
            self.data["ready"].append(search)

    def seen(self, search: str, key: str) -> bool:
        return f"{search}|{key}" in self.data["seen"]

    def mark_seen(self, search: str, key: str) -> None:
        self.data["seen"][f"{search}|{key}"] = _now_ts()

    def was_sent(self, key: str) -> bool:
        return key in self.data["sent"]

    def mark_sent(self, key: str) -> None:
        self.data["sent"][key] = _now_ts()

    def prune(self) -> None:
        now = _now_ts()
        self.data["seen"] = {k: t for k, t in self.data["seen"].items() if now - t < SEEN_DAYS * 86400}
        self.data["sent"] = {k: t for k, t in self.data["sent"].items() if now - t < SENT_DAYS * 86400}

    def save(self) -> None:
        if not self.path:
            return
        self.prune()
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)
