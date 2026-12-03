"""Модерация комнаты через Matrix CS API."""

from __future__ import annotations

import logging

import aiohttp

from setka_bot.matrix_auth import MatrixAuthManager

logger = logging.getLogger("feniks.mod")

_FRIENDLY_ERRORS = {
    403: "Недостаточно прав (M_FORBIDDEN).",
    401: "Ошибка авторизации бота.",
    404: "Комната или пользователь не найден.",
}


async def _auth_headers(auth: MatrixAuthManager) -> dict[str, str]:
    token = await auth.get_access_token()
    return {"Authorization": f"Bearer {token}"}


def _friendly_error(status: int, data: object) -> str:
    if isinstance(data, dict) and data.get("error"):
        err = str(data["error"])
        errcode = str(data.get("errcode") or "")
        if errcode == "M_FORBIDDEN":
            return "Matrix отклонил действие: недостаточно прав в комнате."
        if errcode == "M_LIMIT_EXCEEDED":
            return "Слишком много запросов. Подождите немного."
        return err
    return _FRIENDLY_ERRORS.get(status, f"Ошибка HTTP {status}")


async def kick_user(
    auth: MatrixAuthManager,
    homeserver: str,
    *,
    room_id: str,
    user_id: str,
    reason: str | None = None,
    session: aiohttp.ClientSession,
) -> tuple[bool, str]:
    url = f"{homeserver.rstrip('/')}/_matrix/client/v3/rooms/{room_id}/kick"
    body: dict[str, str] = {"user_id": user_id}
    if reason:
        body["reason"] = reason[:480]
    async with session.post(
        url,
        json=body,
        headers=await _auth_headers(auth),
        timeout=aiohttp.ClientTimeout(total=20),
    ) as resp:
        if resp.status in (200, 204):
            return True, f"{user_id} исключён из комнаты."
        data = await resp.json(content_type=None)
        logger.warning("kick failed HTTP %s: %s", resp.status, data)
        return False, _friendly_error(resp.status, data)


async def ban_user(
    auth: MatrixAuthManager,
    homeserver: str,
    *,
    room_id: str,
    user_id: str,
    reason: str | None = None,
    session: aiohttp.ClientSession,
) -> tuple[bool, str]:
    url = f"{homeserver.rstrip('/')}/_matrix/client/v3/rooms/{room_id}/ban"
    body: dict[str, str] = {"user_id": user_id}
    if reason:
        body["reason"] = reason[:480]
    async with session.post(
        url,
        json=body,
        headers=await _auth_headers(auth),
        timeout=aiohttp.ClientTimeout(total=20),
    ) as resp:
        if resp.status in (200, 204):
            return True, f"{user_id} забанен."
        data = await resp.json(content_type=None)
        return False, _friendly_error(resp.status, data)


async def unban_user(
    auth: MatrixAuthManager,
    homeserver: str,
    *,
    room_id: str,
    user_id: str,
    reason: str | None = None,
    session: aiohttp.ClientSession,
) -> tuple[bool, str]:
    url = f"{homeserver.rstrip('/')}/_matrix/client/v3/rooms/{room_id}/unban"
    body: dict[str, str] = {"user_id": user_id}
    if reason:
        body["reason"] = reason[:480]
    async with session.post(
        url,
        json=body,
        headers=await _auth_headers(auth),
        timeout=aiohttp.ClientTimeout(total=20),
    ) as resp:
        if resp.status in (200, 204):
            return True, f"С {user_id} снят бан."
        data = await resp.json(content_type=None)
        return False, _friendly_error(resp.status, data)
