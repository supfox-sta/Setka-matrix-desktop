"""Matrix /sync with E2EE (Megolm) via matrix-nio + libolm."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any, Awaitable, Callable
from urllib.parse import urlparse

from setka_bot.credentials import SetkaBotCredentials
from setka_bot.matrix_auth import MatrixAuthManager, MatrixLoginError, matrix_whoami_info
from setka_bot.matrix_sync import TEXT_MSGTYPES, matrix_message_from_event
from setka_bot.state import save_matrix_device_id

logger = logging.getLogger("setka_bot.sync_nio")

MessageHandler = Callable[[dict[str, Any]], Awaitable[None]]


def _nio_event_content(event: Any) -> dict[str, Any]:
    """matrix-nio ``source`` may be content dict or full wire event."""
    source = getattr(event, "source", {}) or {}
    if not isinstance(source, dict):
        return {}
    inner = source.get("content")
    if isinstance(inner, dict):
        return inner
    return source


def _store_path(creds: SetkaBotCredentials) -> str:
    custom = os.environ.get("SETKA_BOT_STORE_PATH", "").strip()
    if custom:
        return custom
    return os.path.join(
        os.environ.get("SETKA_BOT_STATE_DIR", "."),
        f"setka_store_{creds.matrix_user}",
    )


def _user_id(creds: SetkaBotCredentials) -> str:
    localpart = creds.matrix_user.lstrip("@").split(":")[0]
    host = urlparse(creds.homeserver).hostname or "matrix.setka-matrix.ru"
    return f"@{localpart}:{host}"


def _message_from_nio(room_id: str, event: Any) -> dict[str, Any] | None:
    """Map matrix-nio decrypted room events to Setka Bot API message dict."""
    from nio.events import RoomMessageImage, RoomMessageText

    sender = str(getattr(event, "sender", "") or "")
    if not sender:
        return None
    event_id = str(getattr(event, "event_id", "") or "")
    ts = int(getattr(event, "server_timestamp", 0) or 0)

    if isinstance(event, RoomMessageImage):
        url = str(getattr(event, "url", "") or "").strip()
        if not url.startswith("mxc://"):
            return None
        body = str(getattr(event, "body", "") or "").strip() or "[image]"
        content = _nio_event_content(event)
        return {
            "message_id": event_id,
            "chat_id": room_id,
            "date": ts,
            "from": {"user_id": sender},
            "text": body,
            "body": body,
            "msgtype": "m.image",
            "url": url,
            "content": content,
        }

    if isinstance(event, RoomMessageText):
        body = str(getattr(event, "body", "") or "").strip()
        if not body:
            return None
        msgtype = str(getattr(event, "message_type", "m.text") or "m.text")
        if msgtype not in TEXT_MSGTYPES:
            return None
        content = _nio_event_content(event)
        return {
            "message_id": event_id,
            "chat_id": room_id,
            "date": ts,
            "from": {"user_id": sender},
            "text": body,
            "body": body,
            "msgtype": msgtype,
            "content": content,
        }

    # Fallback: raw Matrix event shape (cleartext rooms)
    if getattr(event, "type", None) == "m.room.message":
        raw = {
            "type": "m.room.message",
            "event_id": event_id,
            "sender": sender,
            "origin_server_ts": ts,
            "content": getattr(event, "source", {}) or {},
        }
        return matrix_message_from_event(raw, room_id)

    return None


class SetkaBotMatrixSyncE2EE:
    """
    Long-poll ``/sync`` with Olm/Megolm decryption (``matrix-nio[e2e]``).

    Requires system ``libolm`` (3.x) and::

        pip install "matrix-nio[e2e]"
    """

    def __init__(
        self,
        creds: SetkaBotCredentials,
        *,
        auth: MatrixAuthManager | None = None,
        device_name: str | None = None,
    ):
        self._creds = creds
        self._auth = auth
        self._user_id = _user_id(creds)
        self._device_name = device_name or f"SetkaBot/{creds.matrix_user}"

    async def _resolve_device_id(self, client: Any, access_token: str, user_id: str) -> str:
        device_id = ""
        if self._auth is not None:
            device_id = str(self._auth.device_id or "").strip()
        if device_id:
            return device_id
        if self._auth is not None and self._auth._http is not None:
            info = await matrix_whoami_info(
                self._creds.homeserver,
                access_token,
                session=self._auth._http,
            )
            if info and info.get("device_id"):
                device_id = info["device_id"]
                save_matrix_device_id(device_id)
                if hasattr(self._auth, "_remember_device_id"):
                    self._auth._remember_device_id(device_id)
                return device_id
        client.access_token = access_token
        client.user_id = user_id
        whoami = await client.whoami()
        device_id = str(getattr(whoami, "device_id", "") or "").strip()
        if not device_id:
            raise MatrixLoginError("Matrix whoami returned no device_id — E2EE cannot work")
        save_matrix_device_id(device_id)
        if self._auth is not None and hasattr(self._auth, "_remember_device_id"):
            self._auth._remember_device_id(device_id)
        return device_id

    async def _apply_mas_session(self, client: Any) -> str:
        """MAS login + stable device_id for Olm/Megolm (nio ``restore_login``)."""
        if self._auth is None:
            raise MatrixLoginError("MatrixAuthManager is required for MAS homeservers")
        access_token = await self._auth.get_access_token()
        user_id = self._auth.user_id or self._user_id
        device_id = await self._resolve_device_id(client, access_token, user_id)
        client.restore_login(user_id, device_id, access_token)
        logger.info(
            "matrix-nio session as %s device %s (MAS password login, E2EE)",
            user_id,
            device_id,
        )
        return user_id

    async def _refresh_client_token(self, client: Any) -> None:
        """MAS tokens expire ~5 min — keep matrix-nio client in sync with MatrixAuthManager."""
        if self._auth is None:
            return
        token = await self._auth.get_access_token()
        if token and token != getattr(client, "access_token", None):
            client.access_token = token
            logger.info("matrix-nio access token refreshed")

    async def _sync_loop(self, client: Any, *, poll_timeout_ms: int) -> None:
        """
        Manual /sync loop (not ``sync_forever``).

        ``sync_forever`` on expired MAS tokens spins without sleep (hundreds of
        ``next_batch`` warnings/sec) and starves getUpdates.
        """
        from nio import SyncError

        failures = 0
        while True:
            try:
                await self._refresh_client_token(client)
                response = await client.sync(timeout=poll_timeout_ms, full_state=False)
                if isinstance(response, SyncError):
                    failures += 1
                    status = int(getattr(response, "status_code", 0) or 0)
                    message = str(getattr(response, "message", response) or response)
                    logger.warning(
                        "matrix-nio sync error (failures=%s, HTTP %s): %s",
                        failures,
                        status or "?",
                        message[:200],
                    )
                    if status in (401, 403) or "token" in message.lower():
                        await self._auth.on_unauthorized()  # type: ignore[union-attr]
                        await self._refresh_client_token(client)
                    wait = min(60.0, 2.0 ** min(failures, 6))
                    await asyncio.sleep(wait)
                    continue
                failures = 0
            except asyncio.CancelledError:
                raise
            except Exception as e:
                failures += 1
                logger.warning(
                    "matrix-nio sync exception (failures=%s): %s",
                    failures,
                    e,
                )
                try:
                    await self._auth.on_unauthorized()  # type: ignore[union-attr]
                    await self._refresh_client_token(client)
                except Exception:
                    pass
                await asyncio.sleep(min(60.0, 2.0 ** min(failures, 6)))

    async def run_forever(self, on_message: MessageHandler, *, poll_timeout_ms: int = 30_000) -> None:
        import shutil

        from nio import (
            AsyncClient,
            AsyncClientConfig,
            ForwardedRoomKeyEvent,
            MegolmEvent,
            RoomKeyEvent,
        )
        from nio.events import Event, InviteMemberEvent, RoomMessageImage, RoomMessageText

        logging.getLogger("nio.rooms").setLevel(logging.WARNING)
        logging.getLogger("nio.responses").setLevel(logging.ERROR)

        store_path = _store_path(self._creds)
        if os.environ.get("SETKA_BOT_CLEAR_CRYPTO_STORE", "").strip().lower() in (
            "1",
            "true",
            "yes",
        ):
            shutil.rmtree(store_path, ignore_errors=True)
            logger.info("Cleared matrix-nio crypto store at %s", store_path)
        os.makedirs(store_path, exist_ok=True)

        config = AsyncClientConfig(
            encryption_enabled=True,
            store_sync_tokens=True,
        )
        client = AsyncClient(
            self._creds.homeserver,
            self._user_id,
            store_path=store_path,
            config=config,
        )

        await self._apply_mas_session(client)

        try:
            if client.should_upload_keys:
                await client.keys_upload()
                logger.info("matrix-nio uploaded Olm device keys")
        except Exception as e:
            logger.warning("matrix-nio keys_upload failed (E2EE may be limited): %s", e)

        logger.info("matrix-nio sync loop started (MAS token auto-refresh)")
        boot_ms = int(time.time() * 1000) - 10_000
        pending_megolm: dict[str, list[tuple[str, MegolmEvent]]] = {}
        requested_sessions: set[str] = set()

        async def _deliver(room_id: str, event: Any) -> None:
            if str(getattr(event, "sender", "")) == self._user_id:
                return
            ts = int(getattr(event, "server_timestamp", 0) or 0)
            if ts and ts < boot_ms:
                return
            message = _message_from_nio(room_id, event)
            if message is None:
                return
            logger.info(
                "m.text from %s in %s: %s",
                message["from"]["user_id"],
                room_id,
                str(message["text"])[:80],
            )
            await on_message(message)

        async def _retry_pending(session_id: str) -> None:
            items = pending_megolm.pop(session_id, [])
            if not items:
                return
            for room_id, megolm in items:
                try:
                    decrypted = client.decrypt_event(megolm)
                except Exception as e:
                    logger.debug("decrypt_event retry failed for %s: %s", megolm.event_id, e)
                    continue
                if not isinstance(decrypted, Event):
                    continue
                parsed = Event.parse_event(decrypted.source)
                await _deliver(room_id, parsed)

        async def on_text(room: Any, event: RoomMessageText) -> None:
            room_id = str(getattr(room, "room_id", "") or "")
            await _deliver(room_id, event)

        async def on_image(room: Any, event: RoomMessageImage) -> None:
            room_id = str(getattr(room, "room_id", "") or "")
            await _deliver(room_id, event)

        async def on_megolm(room: Any, event: MegolmEvent) -> None:
            room_id = str(getattr(room, "room_id", "") or "")
            ts = int(getattr(event, "server_timestamp", 0) or 0)
            if ts and ts < boot_ms:
                return
            session_id = str(getattr(event, "session_id", "") or "")
            if session_id:
                pending_megolm.setdefault(session_id, []).append((room_id, event))
            if session_id and session_id not in requested_sessions:
                requested_sessions.add(session_id)
                try:
                    await client.request_room_key(event)
                except Exception as e:
                    logger.debug("request_room_key failed: %s", e)
                logger.info(
                    "E2EE ciphertext in %s from %s — requested room key "
                    "(send a new message after bot joined; device=%s)",
                    room_id,
                    getattr(event, "sender", "?"),
                    client.device_id,
                )

        async def on_room_key(event: RoomKeyEvent) -> None:
            session_id = str(getattr(event, "session_id", "") or "")
            if session_id:
                await _retry_pending(session_id)

        async def on_forwarded_room_key(event: ForwardedRoomKeyEvent) -> None:
            session_id = str(getattr(event, "session_id", "") or "")
            if session_id:
                await _retry_pending(session_id)

        async def on_invite(room: Any, event: InviteMemberEvent) -> None:
            if getattr(event, "state_key", "") != self._user_id:
                return
            room_id = str(getattr(room, "room_id", "") or "")
            logger.info("Auto-join invite to %s", room_id)
            await client.join(room_id)

        client.add_event_callback(on_text, RoomMessageText)
        client.add_event_callback(on_image, RoomMessageImage)
        client.add_event_callback(on_megolm, MegolmEvent)
        client.add_event_callback(on_invite, InviteMemberEvent)
        client.add_to_device_callback(on_room_key, RoomKeyEvent)
        client.add_to_device_callback(on_forwarded_room_key, ForwardedRoomKeyEvent)

        refresh_sec = float(os.environ.get("SETKA_BOT_TOKEN_REFRESH_SEC", "240"))

        async def _token_refresh_loop() -> None:
            while True:
                await asyncio.sleep(refresh_sec)
                try:
                    await self._refresh_client_token(client)
                except Exception as e:
                    logger.warning("matrix-nio periodic token refresh failed: %s", e)

        await asyncio.gather(
            self._sync_loop(client, poll_timeout_ms=poll_timeout_ms),
            _token_refresh_loop(),
        )
