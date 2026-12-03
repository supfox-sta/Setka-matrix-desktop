"""Matrix /sync client — receive ``m.room.message`` (``m.text``)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable

import aiohttp

from setka_bot.matrix_auth import MatrixAuthManager

logger = logging.getLogger("setka_bot.sync")

MessageHandler = Callable[[dict[str, Any]], Awaitable[None]]

TEXT_MSGTYPES = frozenset({"m.text", "m.notice"})


def matrix_message_from_event(event: dict[str, Any], room_id: str) -> dict[str, Any] | None:
    """Build a Setka Bot API message dict from a Matrix ``m.room.message`` event."""
    if event.get("type") != "m.room.message":
        return None
    content = event.get("content") or {}
    if not isinstance(content, dict):
        return None
    msgtype = str(content.get("msgtype") or "m.text")
    sender = str(event.get("sender") or "")
    if not sender:
        return None
    if msgtype == "m.image":
        url = str(content.get("url") or "").strip()
        if not url.startswith("mxc://"):
            return None
        body = str(content.get("body") or "").strip() or "[image]"
        return {
            "message_id": str(event.get("event_id") or ""),
            "chat_id": room_id,
            "date": int(event.get("origin_server_ts") or 0),
            "from": {"user_id": sender},
            "text": body,
            "body": body,
            "msgtype": "m.image",
            "url": url,
            "content": content,
        }
    if msgtype not in TEXT_MSGTYPES:
        return None
    body = str(content.get("body") or "").strip()
    if not body:
        return None
    return {
        "message_id": str(event.get("event_id") or ""),
        "chat_id": room_id,
        "date": int(event.get("origin_server_ts") or 0),
        "from": {"user_id": sender},
        "text": body,
        "body": body,
        "msgtype": msgtype,
        "content": content,
    }


class SetkaBotMatrixSync:
    """Long-poll ``/sync`` and deliver ``m.text`` / ``m.notice`` room messages."""

    def __init__(
        self,
        homeserver: str,
        auth: MatrixAuthManager,
        *,
        session: aiohttp.ClientSession,
    ):
        self._homeserver = homeserver.rstrip("/")
        self._auth = auth
        self._session = session
        self._since: str | None = None
        self._bot_user_id: str | None = None

    async def _headers(self) -> dict[str, str]:
        token = await self._auth.get_access_token()
        return {"Authorization": f"Bearer {token}"}

    async def resolve_user_id(self) -> str | None:
        if self._bot_user_id:
            return self._bot_user_id
        for attempt in range(2):
            async with self._session.get(
                f"{self._homeserver}/_matrix/client/v3/account/whoami",
                headers=await self._headers(),
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                data = await resp.json()
                if resp.status == 401 and attempt == 0:
                    await self._auth.on_unauthorized()
                    continue
                if resp.status >= 400:
                    logger.warning(
                        "Matrix whoami failed (HTTP %s): %s — /sync disabled, use getUpdates",
                        resp.status,
                        data,
                    )
                    return None
                user_id = str(data.get("user_id") or "")
                if not user_id:
                    logger.warning("Matrix whoami returned no user_id: %s", data)
                    return None
                self._bot_user_id = user_id
                return user_id
        return None

    async def run_forever(self, on_message: MessageHandler, *, poll_timeout_ms: int = 30_000) -> None:
        bot_user_id = await self.resolve_user_id()
        if not bot_user_id:
            return
        logger.info("Matrix /sync listening for m.text as %s", bot_user_id)

        while True:
            params: dict[str, str | int] = {"timeout": poll_timeout_ms}
            if self._since:
                params["since"] = self._since
            try:
                async with self._session.get(
                    f"{self._homeserver}/_matrix/client/v3/sync",
                    params=params,
                    headers=await self._headers(),
                    timeout=aiohttp.ClientTimeout(total=(poll_timeout_ms // 1000) + 15),
                ) as resp:
                    if resp.status == 401:
                        logger.info("Matrix sync token expired, refreshing…")
                        await self._auth.on_unauthorized()
                        continue
                    if resp.status >= 500:
                        text = await resp.text()
                        logger.warning("Matrix sync HTTP %s: %s", resp.status, text[:120])
                        await asyncio.sleep(5)
                        continue
                    data = await resp.json()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.warning("Matrix sync error: %s", e)
                await asyncio.sleep(5)
                continue

            self._since = str(data.get("next_batch") or self._since or "")
            rooms = (data.get("rooms") or {}).get("join") or {}
            for room_id, room_data in rooms.items():
                timeline = (room_data.get("timeline") or {}).get("events") or []
                for event in timeline:
                    if str(event.get("sender") or "") == bot_user_id:
                        continue
                    message = matrix_message_from_event(event, room_id)
                    if message is None:
                        continue
                    logger.info(
                        "m.text from %s in %s: %s",
                        message["from"]["user_id"],
                        room_id,
                        message["text"][:80],
                    )
                    await on_message(message)
