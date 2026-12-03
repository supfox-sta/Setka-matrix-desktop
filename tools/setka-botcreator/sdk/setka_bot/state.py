"""Persist getUpdates offset and processed Matrix event ids across restarts."""



from __future__ import annotations



import json

import os

from pathlib import Path



_DEFAULT_MAX_SEEN = 5000





def _default_state_dir() -> Path:

    return Path.home() / ".setka-bot"





def _state_dir() -> Path:

    raw = os.environ.get("SETKA_BOT_STATE_DIR", "").strip()

    path = Path(raw) if raw else _default_state_dir()

    path.mkdir(parents=True, exist_ok=True)

    return path





def load_updates_offset() -> int | None:

    path = _state_dir() / "updates_offset"

    try:

        return max(0, int(path.read_text(encoding="utf-8").strip()))

    except Exception:

        return None





def save_updates_offset(offset: int) -> None:

    (_state_dir() / "updates_offset").write_text(str(max(0, int(offset))), encoding="utf-8")





def load_seen_message_ids() -> set[str]:

    path = _state_dir() / "seen_message_ids.json"

    try:

        data = json.loads(path.read_text(encoding="utf-8"))

        if isinstance(data, list):

            return {str(x) for x in data if x}

    except Exception:

        pass

    return set()





def save_seen_message_ids(seen: set[str]) -> None:

    max_seen = int(os.environ.get("SETKA_BOT_MAX_SEEN_IDS", str(_DEFAULT_MAX_SEEN)))

    items = list(seen)

    if len(items) > max_seen:

        items = items[-max_seen:]

    (_state_dir() / "seen_message_ids.json").write_text(

        json.dumps(items),

        encoding="utf-8",

    )





def load_matrix_device_id() -> str | None:

    path = _state_dir() / "matrix_device_id"

    try:

        value = path.read_text(encoding="utf-8").strip()

        return value or None

    except Exception:

        return None





def save_matrix_device_id(device_id: str) -> None:

    value = str(device_id or "").strip()

    if not value:

        return

    (_state_dir() / "matrix_device_id").write_text(value, encoding="utf-8")

