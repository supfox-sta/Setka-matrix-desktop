"""Мут в комнате: удалять все сообщения пользователя до /unmute."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any


def _state_dir() -> Path:
    raw = os.environ.get("SETKA_BOT_STATE_DIR", "").strip()
    path = Path(raw) if raw else Path.home() / ".setka-bot"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _load() -> dict[str, dict[str, dict[str, Any]]]:
    path = _state_dir() / "feniks_mutes.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


def _save(data: dict[str, dict[str, dict[str, Any]]]) -> None:
    path = _state_dir() / "feniks_mutes.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


class MuteStore:
    def is_muted(self, room_id: str, user_id: str) -> bool:
        return user_id in (_load().get(room_id) or {})

    def mute(self, room_id: str, user_id: str, *, by: str, reason: str = "") -> None:
        data = _load()
        room = data.setdefault(room_id, {})
        room[user_id] = {
            "by": by,
            "reason": reason[:200],
            "since": int(time.time()),
        }
        _save(data)

    def unmute(self, room_id: str, user_id: str) -> bool:
        data = _load()
        room = data.get(room_id) or {}
        if user_id not in room:
            return False
        del room[user_id]
        if room:
            data[room_id] = room
        else:
            data.pop(room_id, None)
        _save(data)
        return True

    def list_muted(self, room_id: str) -> list[tuple[str, dict[str, Any]]]:
        room = _load().get(room_id) or {}
        return list(room.items())
