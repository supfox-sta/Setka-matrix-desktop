"""HTTP client for Setka Bot API."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import quote

import aiohttp

from setka_bot.exceptions import SetkaBotError, TransientSetkaBotError


class SetkaBotClient:
    """
    Async client for ``/_matrix/client/v3/setka/bot/api/{token}/``.

    ``offset`` passed to :meth:`get_updates` is the **last processed** ``update_id``
    (0 if none). The server returns updates with ``update_id > offset``.
    """

    def __init__(self, homeserver: str, token: str, *, session: aiohttp.ClientSession | None = None):
        self._homeserver = homeserver.rstrip("/")
        self._token = token
        token_path = quote(token, safe="")
        self._api_base = f"{self._homeserver}/_matrix/client/v3/setka/bot/api/{token_path}"
        self._session = session
        self._owns_session = session is None

    async def __aenter__(self) -> "SetkaBotClient":
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60))
            self._owns_session = True
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.close()

    async def close(self) -> None:
        if self._owns_session and self._session is not None:
            await self._session.close()
            self._session = None

    def _session_or_raise(self) -> aiohttp.ClientSession:
        if self._session is None:
            raise SetkaBotError("Client session is not open — use 'async with SetkaBotClient(...)'")
        return self._session

    @staticmethod
    async def _read_json(resp: aiohttp.ClientResponse) -> dict[str, Any]:
        body = await resp.text()
        content_type = (resp.headers.get("Content-Type") or "").lower()
        if resp.status in (502, 503, 504):
            snippet = body[:160].replace("\n", " ")
            raise TransientSetkaBotError(f"HTTP {resp.status} from homeserver: {snippet}")
        if "json" not in content_type:
            snippet = body[:160].replace("\n", " ")
            raise SetkaBotError(
                f"HTTP {resp.status} expected JSON, got {content_type or 'unknown'}: {snippet}"
            )
        try:
            return json.loads(body)
        except json.JSONDecodeError as e:
            raise SetkaBotError(f"Invalid JSON (HTTP {resp.status}): {e}") from e

    async def get_me(self) -> dict[str, Any]:
        session = self._session_or_raise()
        async with session.get(
            f"{self._api_base}/getMe",
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            data = await self._read_json(resp)
            if not data.get("ok"):
                raise SetkaBotError(f"getMe failed: {data}")
            return data

    async def get_updates(self, offset: int = 0, limit: int = 100) -> list[dict[str, Any]]:
        session = self._session_or_raise()
        async with session.get(
            f"{self._api_base}/getUpdates",
            params={"offset": offset, "limit": limit},
            timeout=aiohttp.ClientTimeout(total=30),
        ) as resp:
            data = await self._read_json(resp)
            if not data.get("ok"):
                raise SetkaBotError(f"getUpdates failed: {data}")
            return list(data.get("result", []))

    async def send_message(
        self,
        chat_id: str,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        session = self._session_or_raise()
        body: dict[str, Any] = {"chat_id": chat_id, "text": text}
        if reply_markup:
            body["reply_markup"] = reply_markup
        async with session.post(
            f"{self._api_base}/sendMessage",
            json=body,
            timeout=aiohttp.ClientTimeout(total=30),
        ) as resp:
            data = await self._read_json(resp)
            if not data.get("ok"):
                raise SetkaBotError(f"sendMessage failed: {data}")
            return data

    async def accept_invites(self) -> dict[str, Any]:
        session = self._session_or_raise()
        async with session.post(
            f"{self._api_base}/acceptInvites",
            json={},
            timeout=aiohttp.ClientTimeout(total=30),
        ) as resp:
            data = await self._read_json(resp)
            if not data.get("ok"):
                raise SetkaBotError(f"acceptInvites failed: {data}")
            return data

    async def set_webhook(self, url: str | None) -> dict[str, Any]:
        session = self._session_or_raise()
        endpoint = "deleteWebhook" if url is None else "setWebhook"
        async with session.post(
            f"{self._api_base}/{endpoint}",
            json={"url": url} if url is not None else {},
            timeout=aiohttp.ClientTimeout(total=30),
        ) as resp:
            data = await self._read_json(resp)
            if not data.get("ok"):
                raise SetkaBotError(f"{endpoint} failed: {data}")
            return data

    async def delete_message(self, chat_id: str, message_id: str) -> dict[str, Any]:
        session = self._session_or_raise()
        async with session.post(
            f"{self._api_base}/deleteMessage",
            json={"chat_id": chat_id, "message_id": message_id},
            timeout=aiohttp.ClientTimeout(total=30),
        ) as resp:
            data = await self._read_json(resp)
            if not data.get("ok"):
                raise SetkaBotError(f"deleteMessage failed: {data}")
            return data

    async def edit_message(self, chat_id: str, message_id: str, text: str) -> dict[str, Any]:
        session = self._session_or_raise()
        async with session.post(
            f"{self._api_base}/editMessage",
            json={"chat_id": chat_id, "message_id": message_id, "text": text},
            timeout=aiohttp.ClientTimeout(total=30),
        ) as resp:
            data = await self._read_json(resp)
            if not data.get("ok"):
                raise SetkaBotError(f"editMessage failed: {data}")
            return data

    @staticmethod
    def message_text(
        message: dict[str, Any],
        *,
        bot_mxid: str | None = None,
        group: bool = False,
    ) -> str:
        msgtype = str(message.get("msgtype") or "m.text")
        if msgtype not in ("m.text", "m.notice"):
            return ""
        raw = str(message.get("text") or message.get("body") or "").strip()
        if not raw or not bot_mxid:
            return raw
        from setka_bot.text import prepare_incoming_text

        return prepare_incoming_text(raw, bot_mxid, group=group)

    async def poll_forever(
        self,
        handler: Any,
        *,
        offset: int = 0,
        interval_sec: float = 1.0,
    ) -> None:
        """Poll getUpdates and call ``handler(update)`` for each item."""
        import asyncio

        last_offset = offset
        while True:
            for item in await self.get_updates(last_offset):
                update_id = int(item["update_id"])
                await handler(item.get("update", {}))
                last_offset = update_id
            await asyncio.sleep(interval_sec)
