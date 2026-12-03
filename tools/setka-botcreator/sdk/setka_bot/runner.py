"""High-level bot runner — one env var ``SETKA_BOT_KEY``."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Awaitable, Callable
from typing import Any

import aiohttp

from setka_bot.client import SetkaBotClient
from setka_bot.credentials import SetkaBotCredentials, load_bot_key_from_env
from setka_bot.exceptions import TransientSetkaBotError
from setka_bot.matrix_auth import MatrixAuthManager, MatrixLoginError
from setka_bot.matrix_sync import SetkaBotMatrixSync
from setka_bot.state import (
    load_seen_message_ids,
    load_updates_offset,
    save_seen_message_ids,
    save_updates_offset,
)

logger = logging.getLogger("setka_bot.runner")

MessageHandler = Callable[[dict[str, Any]], Awaitable[None]]


def _matrix_e2ee_enabled() -> bool:
    raw = os.environ.get("SETKA_BOT_MATRIX_E2EE", "1").strip().lower()
    return raw not in ("0", "false", "no")


def _matrix_nio_available() -> bool:
    try:
        import nio  # noqa: F401

        return True
    except ImportError:
        return False


def _use_getupdates(use_matrix_sync: bool) -> bool:
    """Poll getUpdates unless disabled (works without Matrix password; dedup avoids doubles)."""
    raw = os.environ.get("SETKA_BOT_GETUPDATES", "1").strip().lower()
    return raw not in ("0", "false", "no")


class SetkaBot:
    """Bot runtime: Bot API + optional Matrix /sync (E2EE via matrix-nio when installed)."""

    def __init__(self, creds: SetkaBotCredentials, *, session: aiohttp.ClientSession):
        self.creds = creds
        self._session = session
        self._client = SetkaBotClient(creds.homeserver, creds.api_token, session=session)
        self._auth = MatrixAuthManager(
            creds.homeserver,
            creds.matrix_user,
            creds.matrix_password,
            session=session,
            device_name=f"SetkaBot/{creds.matrix_user}",
        )

    @classmethod
    def from_env(cls, session: aiohttp.ClientSession) -> "SetkaBot":
        return cls(load_bot_key_from_env(), session=session)

    @property
    def client(self) -> SetkaBotClient:
        return self._client

    @property
    def auth(self) -> MatrixAuthManager:
        return self._auth

    async def accept_invites(self) -> None:
        try:
            await self._client.accept_invites()
        except Exception as e:
            logger.warning("acceptInvites: %s", e)

    async def _resolve_poll_offset(self, explicit: int) -> int:
        if explicit > 0:
            return explicit
        saved = load_updates_offset()
        if saved is not None:
            return saved
        try:
            me = await self._client.get_me()
            next_id = int((me.get("result") or {}).get("next_update_id") or 1)
            start = max(0, next_id - 1)
            save_updates_offset(start)
            logger.info("getUpdates skip backlog — start offset=%s (next_update_id=%s)", start, next_id)
            return start
        except Exception as e:
            logger.warning("getUpdates offset bootstrap failed: %s", e)
            return 0

    async def send_message(
        self,
        chat_id: str,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self._client.send_message(chat_id, text, reply_markup=reply_markup)

    async def poll_forever(
        self,
        handler: MessageHandler,
        *,
        offset: int = 0,
        interval_sec: float = 1.0,
    ) -> None:
        last_offset = offset
        while True:
            try:
                for item in await self._client.get_updates(last_offset):
                    update_id = int(item["update_id"])
                    update = item.get("update", {})
                    if "message" in update:
                        await handler(update["message"])
                    last_offset = update_id
                    save_updates_offset(last_offset)
            except TransientSetkaBotError as e:
                logger.warning("Homeserver unavailable: %s", e)
                await asyncio.sleep(5)
            except Exception:
                logger.exception("poll error")
            await asyncio.sleep(interval_sec)

    async def matrix_sync_forever(self, handler: MessageHandler) -> None:
        if _matrix_e2ee_enabled() and _matrix_nio_available():
            from setka_bot.matrix_sync_nio import SetkaBotMatrixSyncE2EE

            sync = SetkaBotMatrixSyncE2EE(self.creds, auth=self._auth)
            await sync.run_forever(handler)
            return
        if _matrix_e2ee_enabled() and not _matrix_nio_available():
            logger.warning(
                "SETKA_BOT_MATRIX_E2EE=1 but matrix-nio is not installed — "
                "falling back to cleartext /sync. "
                'Install: apt install libolm3 && pip install "matrix-nio[e2e]"'
            )
        sync = SetkaBotMatrixSync(self.creds.homeserver, self._auth, session=self._session)
        await sync.run_forever(handler)

    async def _matrix_sync_forever_safe(self, handler: MessageHandler) -> None:
        delay = 5.0
        while True:
            try:
                await self.matrix_sync_forever(handler)
                return
            except MatrixLoginError as e:
                logger.error(
                    "Matrix /sync disabled (%s). Check MAS password in SETKA_BOT_KEY "
                    "or run /newkey. getUpdates still active.",
                    e,
                )
                return
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Matrix /sync stopped, retry in %.0fs", delay)
                await asyncio.sleep(delay)
                delay = min(120.0, delay * 2)

    async def run(
        self,
        handler: MessageHandler,
        *,
        use_matrix_sync: bool = True,
        poll_offset: int = 0,
    ) -> None:
        """
        Run bot with getUpdates (+ optional Matrix /sync).

        E2EE rooms: install ``matrix-nio[e2e]`` + libolm (see SDK README).
        Cleartext fallback: getUpdates from Synapse (groups need ``@mybot_bot``).
        """
        seen_ids = load_seen_message_ids()
        if seen_ids:
            logger.info("Restored %s processed message id(s) from disk", len(seen_ids))
        dedup_lock = asyncio.Lock()

        async def deduped(msg: dict[str, Any]) -> None:
            mid = str(msg.get("message_id") or "")
            dedup_key = mid or "|".join(
                (
                    str(msg.get("chat_id") or ""),
                    str(msg.get("date") or ""),
                    str(msg.get("from", {}).get("user_id") or ""),
                    str(msg.get("text") or msg.get("body") or "")[:120],
                )
            )
            async with dedup_lock:
                if dedup_key in seen_ids:
                    return
                seen_ids.add(dedup_key)
                save_seen_message_ids(seen_ids)
            await handler(msg)

        await self.accept_invites()

        async def _invite_loop() -> None:
            while True:
                await asyncio.sleep(float(os.environ.get("SETKA_BOT_INVITE_SEC", "30")))
                await self.accept_invites()

        tasks: list[asyncio.Task[None]] = [
            asyncio.create_task(_invite_loop(), name="accept-invites"),
        ]
        if use_matrix_sync:
            tasks.append(
                asyncio.create_task(self._matrix_sync_forever_safe(deduped), name="matrix-sync")
            )
        if _use_getupdates(use_matrix_sync):
            poll_start = await self._resolve_poll_offset(poll_offset)
            if poll_start > 0:
                logger.info("getUpdates resume offset=%s", poll_start)
            tasks.append(
                asyncio.create_task(
                    self.poll_forever(deduped, offset=poll_start),
                    name="getUpdates",
                )
            )
        else:
            logger.info("getUpdates disabled — matrix-nio /sync handles all rooms")
        if not tasks:
            raise RuntimeError("No message transport enabled (sync and getUpdates both off)")
        await asyncio.gather(*tasks)
