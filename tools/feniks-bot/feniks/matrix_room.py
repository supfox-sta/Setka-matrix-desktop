"""Matrix: power levels, участники, определение ЛС."""

from __future__ import annotations

import logging
from typing import Any

import aiohttp

from setka_bot.matrix_auth import MatrixAuthManager

logger = logging.getLogger("feniks.room")

# Эвристика: в ЛС ровно 2 участника и room id не похож на большой канал.
# Точнее — через joined_members count из state (упрощённо через API).


async def _auth_headers(auth: MatrixAuthManager) -> dict[str, str]:
    token = await auth.get_access_token()
    return {"Authorization": f"Bearer {token}"}


async def fetch_power_levels(
    auth: MatrixAuthManager,
    homeserver: str,
    room_id: str,
    session: aiohttp.ClientSession,
) -> dict[str, Any] | None:
    url = f"{homeserver.rstrip('/')}/_matrix/client/v3/rooms/{room_id}/state/m.room.power_levels"
    try:
        async with session.get(
            url,
            headers=await _auth_headers(auth),
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            if resp.status != 200:
                return None
            data = await resp.json()
            return data if isinstance(data, dict) else None
    except Exception as e:
        logger.warning("power_levels %s: %s", room_id, e)
        return None


async def fetch_event_sender(
    auth: MatrixAuthManager,
    homeserver: str,
    room_id: str,
    event_id: str,
    session: aiohttp.ClientSession,
) -> str | None:
    url = (
        f"{homeserver.rstrip('/')}/_matrix/client/v3/rooms/{room_id}/event/{event_id}"
    )
    try:
        async with session.get(
            url,
            headers=await _auth_headers(auth),
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            if resp.status != 200:
                return None
            data = await resp.json()
            sender = str(data.get("sender") or "").strip()
            return sender or None
    except Exception as e:
        logger.warning("event %s in %s: %s", event_id, room_id, e)
        return None


async def fetch_joined_members(
    auth: MatrixAuthManager,
    homeserver: str,
    room_id: str,
    session: aiohttp.ClientSession,
) -> list[str]:
    url = f"{homeserver.rstrip('/')}/_matrix/client/v3/rooms/{room_id}/joined_members"
    try:
        async with session.get(
            url,
            headers=await _auth_headers(auth),
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            if resp.status != 200:
                return []
            data = await resp.json()
            joined = data.get("joined") if isinstance(data, dict) else {}
            return list(joined.keys()) if isinstance(joined, dict) else []
    except Exception as e:
        logger.warning("joined_members %s: %s", room_id, e)
        return []


def user_pl(power_levels: dict[str, Any], user_id: str) -> int:
    users = power_levels.get("users") or {}
    if user_id in users:
        return int(users[user_id])
    return int(power_levels.get("users_default") or 0)


async def guess_is_dm(
    auth: MatrixAuthManager,
    homeserver: str,
    room_id: str,
    bot_id: str,
    session: aiohttp.ClientSession,
) -> bool:
    members = await fetch_joined_members(auth, homeserver, room_id, session)
    if not members:
        return False
    if len(members) == 2 and bot_id in members:
        return True
    return False


async def list_staff(
    auth: MatrixAuthManager,
    homeserver: str,
    room_id: str,
    session: aiohttp.ClientSession,
    *,
    min_pl: int = 50,
) -> list[tuple[str, int]]:
    pl = await fetch_power_levels(auth, homeserver, room_id, session)
    if not pl:
        return []
    members = await fetch_joined_members(auth, homeserver, room_id, session)
    staff: list[tuple[str, int]] = []
    for mxid in members:
        level = user_pl(pl, mxid)
        if level >= min_pl:
            staff.append((mxid, level))
    staff.sort(key=lambda x: -x[1])
    return staff
