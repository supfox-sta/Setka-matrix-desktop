"""Суточные лимиты на «ежедневки» (как в Iris/Rose)."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

MSK = ZoneInfo("Europe/Moscow")


class DailyLimiter:
    def __init__(self) -> None:
        self._used: dict[tuple[str, str, str], str] = {}

    def _today(self) -> str:
        return datetime.now(MSK).date().isoformat()

    def can_use(self, room_id: str, user_id: str, command: str) -> bool:
        key = (room_id, user_id, command)
        return self._used.get(key) != self._today()

    def mark_used(self, room_id: str, user_id: str, command: str) -> None:
        self._used[(room_id, user_id, command)] = self._today()

    def next_in(self, room_id: str, user_id: str, command: str) -> str:
        if self.can_use(room_id, user_id, command):
            return ""
        return "Уже использовали сегодня. Новая попытка завтра (МСК)."
