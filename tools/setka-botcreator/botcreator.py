#!/usr/bin/env python3
"""
Setka BotCreator — management bot for Setka Matrix.

Polls Setka Bot API (getUpdates) and performs owner actions via
/_matrix/client/v3/setka/botcreator/dispatch (service token).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
import aiohttp

from setka_bot import (
    MatrixAuthManager,
    MatrixLoginError,
    SetkaBotClient,
    SetkaBotMatrixSync,
    TransientSetkaBotError,
    format_bot_key,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("setka-botcreator")

USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9_]{1,30}[a-z0-9]$")
STATE_PATH = Path(os.environ.get("SETKA_BOTCREATOR_STATE", "/var/lib/setka-botcreator/state.json"))
MAX_PROCESSED_IDS = 2000
CANCEL_HINT = "/cancel — отмена текущего шага"

BOT_API_GUIDE = """Setka Bot API

SDK: один env SETKA_BOT_KEY=логин:пароль:setka_…
Документация: tools/setka-botcreator/API.md

Bot API URL:
  {base}/_matrix/client/v3/setka/bot/api/{{token}}/

getMe, getUpdates, sendMessage, editMessage, deleteMessage, acceptInvites

ЛС — любой текст. Группа — @mybot_bot /команда
E2EE — relay из Setka Web в getUpdates"""


@dataclass
class Config:
    homeserver: str
    bot_token: str
    service_token: str
    matrix_user: str
    matrix_password: str
    poll_interval_sec: float = 1.0
    invite_interval_sec: float = 15.0
    state_path: Path = STATE_PATH

    @classmethod
    def from_env(cls) -> "Config":
        homeserver = os.environ.get("SETKA_HOMESERVER", "https://matrix.setka-matrix.ru").rstrip("/")
        bot_token = os.environ["SETKA_BOTCREATOR_TOKEN"]
        service_token = os.environ["SETKA_BOTCREATOR_SERVICE_TOKEN"]
        matrix_user = os.environ.get("SETKA_BOTCREATOR_MATRIX_USER", "bottool_bot").strip()
        matrix_user = matrix_user.lstrip("@").split(":")[0]
        matrix_password = os.environ.get("SETKA_BOTCREATOR_MATRIX_PASSWORD", "").strip()
        poll = float(os.environ.get("SETKA_BOTCREATOR_POLL_SEC", "1.0"))
        invite = float(os.environ.get("SETKA_BOTCREATOR_INVITE_SEC", "15.0"))
        state_path = Path(os.environ.get("SETKA_BOTCREATOR_STATE", str(STATE_PATH)))
        return cls(
            homeserver=homeserver,
            bot_token=bot_token,
            service_token=service_token,
            matrix_user=matrix_user,
            matrix_password=matrix_password,
            poll_interval_sec=poll,
            invite_interval_sec=invite,
            state_path=state_path,
        )


@dataclass
class UserSession:
    step: str | None = None
    draft: dict[str, Any] = field(default_factory=dict)


@dataclass
class BotCreatorState:
    offset: int = 0
    sessions: dict[str, UserSession] = field(default_factory=dict)
    processed_ids: list[str] = field(default_factory=list)
    last_bot_message: dict[str, str] = field(default_factory=dict)
    def remember_processed(self, item_id: str) -> bool:
        """Return True if already processed (duplicate)."""
        if item_id in self.processed_ids:
            return True
        self.processed_ids.append(item_id)
        if len(self.processed_ids) > MAX_PROCESSED_IDS:
            self.processed_ids = self.processed_ids[-MAX_PROCESSED_IDS:]
        return False


def load_botcreator_state(path: Path) -> BotCreatorState | None:
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        sessions: dict[str, UserSession] = {}
        for user_id, data in (raw.get("sessions") or {}).items():
            if not isinstance(data, dict):
                continue
            sessions[user_id] = UserSession(
                step=data.get("step"),
                draft=dict(data.get("draft") or {}),
            )
        return BotCreatorState(
            offset=int(raw.get("offset", 0)),
            sessions=sessions,
            processed_ids=list(raw.get("processed_ids") or []),
            last_bot_message=dict(raw.get("last_bot_message") or {}),
        )
    except Exception as e:
        logger.warning("Could not load state from %s: %s", path, e)
        return None


def save_botcreator_state(path: Path, state: BotCreatorState) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "offset": state.offset,
            "sessions": {
                user_id: {"step": sess.step, "draft": sess.draft}
                for user_id, sess in state.sessions.items()
                if sess.step is not None or sess.draft
            },
            "processed_ids": state.processed_ids[-MAX_PROCESSED_IDS:],
            "last_bot_message": state.last_bot_message,
        }
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except Exception as e:
        logger.warning("Could not save state to %s: %s", path, e)


class SetkaBotApi:
    def __init__(
        self,
        config: Config,
        client: SetkaBotClient,
        matrix_auth: MatrixAuthManager | None = None,
    ):
        self._config = config
        self._client = client
        self._matrix_auth = matrix_auth

    async def wait_until_ready(self, timeout_sec: float = 120.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout_sec
        attempt = 0
        while time.monotonic() < deadline:
            attempt += 1
            try:
                data = await self._client.get_me()
                bot_user = (data.get("result") or {}).get("bot_user_id", "?")
                logger.info("Setka Bot API ready (%s)", bot_user)
                return data
            except TransientSetkaBotError as e:
                logger.warning("Waiting for homeserver (attempt %s): %s", attempt, e)
            except Exception as e:
                logger.warning("Waiting for Setka Bot API (attempt %s): %s", attempt, e)
            await asyncio.sleep(min(2 + attempt * 0.5, 10))
        raise RuntimeError("Setka Bot API did not become ready — check Synapse and nginx")

    async def accept_invites(self) -> dict[str, Any]:
        data = await self._client.accept_invites()
        joined = list((data.get("result") or {}).get("joined") or [])
        if joined:
            logger.info("Accepted %s pending invite(s): %s", len(joined), joined)
        return data

    async def get_updates(self, offset: int) -> list[dict[str, Any]]:
        return await self._client.get_updates(offset)

    async def send_message(
        self,
        chat_id: str,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> str | None:
        try:
            data = await self._client.send_message(chat_id, text, reply_markup=reply_markup)
            return str((data.get("result") or {}).get("message_id") or "") or None
        except Exception as e:
            logger.warning("sendMessage failed: %s", e)
            return None

    async def delete_message(self, chat_id: str, message_id: str) -> bool:
        try:
            await self._client.delete_message(chat_id, message_id)
            return True
        except Exception as e:
            logger.warning("deleteMessage failed: %s", e)
            return False

    async def edit_message(self, chat_id: str, message_id: str, text: str) -> str | None:
        try:
            data = await self._client.edit_message(chat_id, message_id, text)
            return str((data.get("result") or {}).get("message_id") or "") or None
        except Exception as e:
            logger.warning("editMessage failed: %s", e)
            return None

    async def dispatch(
        self,
        owner_user_id: str,
        action: str,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        session = self._client._session_or_raise()
        url = f"{self._config.homeserver}/_matrix/client/v3/setka/botcreator/dispatch"
        headers = {"Authorization": f"Bearer {self._config.service_token}"}
        body = {
            "owner_user_id": owner_user_id,
            "action": action,
            "params": params,
        }
        async with session.post(
            url,
            json=body,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=30),
        ) as resp:
            raw = await resp.text()
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as e:
                raise RuntimeError(f"Invalid dispatch JSON: {e}") from e
            if resp.status >= 400:
                raise RuntimeError(self._format_dispatch_error(data, resp.status))
            return data

    @staticmethod
    def _format_dispatch_error(data: Any, status: int) -> str:
        if isinstance(data, dict):
            errcode = str(data.get("errcode") or "")
            error = str(data.get("error") or errcode or "unknown error")
            lower = error.lower()
            if status == 409 or errcode == "M_USER_IN_USE" or "already taken" in lower:
                return (
                    f"Имя уже занято ({error}).\n"
                    f"/mybots — ваши боты\n"
                    f"/newbot — другое имя\n"
                    f"{CANCEL_HINT}"
                )
            if "could not provision bot" in lower:
                return f"{error}\n/mybots — проверьте список\n{CANCEL_HINT}"
            if "mas not configured" in lower or "could not set mas password" in lower:
                return (
                    f"{error}\n\n"
                    "На Synapse нужны MAS credentials (см. debian/set-matrix-password.sh):\n"
                    "SETKA_MAS_URL, SETKA_MAS_CLIENT_ID + SETKA_MAS_CLIENT_SECRET\n"
                    f"{CANCEL_HINT}"
                )
            return f"{error}\n{CANCEL_HINT}"
        return f"{data}\n{CANCEL_HINT}"

class BotCreatorApp:
    def __init__(self, config: Config):
        self._config = config
        self._api: SetkaBotApi | None = None
        self._state = BotCreatorState()
        self._user_locks: dict[str, asyncio.Lock] = {}

    def _session(self, user_id: str) -> UserSession:
        return self._state.sessions.setdefault(user_id, UserSession())

    def _reset_wizard(self, user_id: str, chat_id: str | None = None) -> None:
        state = self._session(user_id)
        state.step = None
        state.draft.clear()
        if chat_id:
            self._state.last_bot_message.pop(chat_id, None)
        self._persist()

    def _wizard_busy_hint(self, step: str | None) -> str:
        labels = {
            "await_username": "создание бота (ожидается username)",
            "await_display_name": "создание бота (ожидается имя)",
            "await_avatar": "установка аватара",
        }
        label = labels.get(step or "", "незавершённый шаг")
        return f"Сейчас активен шаг: {label}.\n{CANCEL_HINT}"

    def _user_lock(self, user_id: str) -> asyncio.Lock:
        return self._user_locks.setdefault(user_id, asyncio.Lock())

    def _persist(self) -> None:
        save_botcreator_state(self._config.state_path, self._state)

    async def _try_join_room(self, chat_id: str) -> None:
        api = self._api
        if api is None:
            return
        try:
            await api.accept_invites()
        except Exception as e:
            logger.warning("acceptInvites before reply: %s", e)

    async def _reply(
        self,
        chat_id: str,
        text: str,
        reply_markup: dict[str, Any] | None = None,
        *,
        replace: bool = False,
        track: bool = True,
    ) -> bool:
        api = self._api
        assert api is not None
        for attempt in range(2):
            if attempt > 0:
                await self._try_join_room(chat_id)
                await asyncio.sleep(0.4)
            if replace and chat_id in self._state.last_bot_message:
                old_id = self._state.last_bot_message[chat_id]
                new_id = await api.edit_message(chat_id, old_id, text)
                if new_id:
                    if track:
                        self._state.last_bot_message[chat_id] = new_id
                    else:
                        self._state.last_bot_message.pop(chat_id, None)
                    self._persist()
                    return True
                logger.warning("editMessage failed for %s, sending new message", chat_id)
                self._state.last_bot_message.pop(chat_id, None)
            msg_id = await api.send_message(chat_id, text, reply_markup=reply_markup)
            if msg_id:
                if track:
                    self._state.last_bot_message[chat_id] = msg_id
                    self._persist()
                return True
        logger.error(
            "sendMessage failed in chat %s — бот не в комнате? "
            "Откройте новый чат: Setka → Настройки → BotCreator → Открыть чат",
            chat_id,
        )
        return False

    async def _consume_user_message(self, chat_id: str, message_id: str) -> bool:
        if not message_id or message_id.startswith("cb:"):
            return False
        api = self._api
        assert api is not None
        return await api.delete_message(chat_id, message_id)

    async def _finish_turn(self, chat_id: str, message_id: str, replied: bool) -> None:
        """Удалять сообщение пользователя только после успешного ответа бота."""
        if replied:
            await self._consume_user_message(chat_id, message_id)

    @staticmethod
    def _image_mxc_url(message: dict[str, Any]) -> str | None:
        msgtype = str(message.get("msgtype") or "")
        if msgtype == "m.image":
            url = str(message.get("url") or "").strip()
            if url.startswith("mxc://"):
                return url
        content = message.get("content")
        if isinstance(content, dict) and str(content.get("msgtype") or "") == "m.image":
            url = str(content.get("url") or "").strip()
            if url.startswith("mxc://"):
                return url
        return None

    def _message_text(self, message: dict[str, Any]) -> str:
        return SetkaBotClient.message_text(message)

    @staticmethod
    def _initial_offset(me: dict[str, Any], loaded: BotCreatorState | None) -> int:
        next_id = int((me.get("result") or {}).get("next_update_id") or 1)
        if loaded is not None:
            offset = loaded.offset
            # Migrate old buggy offsets that used next_update_id directly (+1 semantics).
            if offset >= next_id:
                offset = max(0, next_id - 1)
            return offset
        # No state yet: start at 0 so pending getUpdates (1..next_id-1) are not skipped.
        return 0

    def _matrix_auth(self, http_session: aiohttp.ClientSession) -> MatrixAuthManager | None:
        if not self._config.matrix_password:
            logger.error(
                "SETKA_BOTCREATOR_MATRIX_PASSWORD не задан — укажите пароль аккаунта MAS "
                "(auth.setka-matrix.ru), не access token. "
                "Скрипт: debian/set-matrix-password.sh или /newkey bottool."
            )
            return None
        return MatrixAuthManager(
            self._config.homeserver,
            self._config.matrix_user,
            self._config.matrix_password,
            session=http_session,
            device_name="Setka BotCreator",
        )

    async def _run_matrix_sync(self, sync_client: SetkaBotMatrixSync) -> None:
        try:
            logger.info("Matrix /sync task starting (m.text listener)")
            await sync_client.run_forever(self._on_message)
        except asyncio.CancelledError:
            logger.info("Matrix /sync task stopped")
            raise
        except Exception:
            logger.exception("Matrix /sync task crashed")

    async def run(self) -> None:
        last_invite_check = 0.0
        async with SetkaBotClient(self._config.homeserver, self._config.bot_token) as client:
            matrix_auth = self._matrix_auth(client._session_or_raise())
            if matrix_auth:
                try:
                    await matrix_auth.get_access_token()
                    logger.info(
                        "Matrix login OK for %s (sync/invites; create_bot uses Synapse admin)",
                        matrix_auth.user_id or self._config.matrix_user,
                    )
                except MatrixLoginError as e:
                    logger.error(
                        "Matrix login failed for %s: %s — /newbot не сможет создавать ботов в MAS",
                        self._config.matrix_user,
                        e,
                    )
                    matrix_auth = None
            else:
                logger.warning(
                    "SETKA_BOTCREATOR_MATRIX_PASSWORD не задан — create_bot через MAS недоступен"
                )

            self._api = SetkaBotApi(self._config, client, matrix_auth=matrix_auth)
            logger.info("BotCreator starting on %s", self._config.homeserver)
            me = await self._api.wait_until_ready()
            bot_user_id = str((me.get("result") or {}).get("bot_user_id") or "")

            loaded = load_botcreator_state(self._config.state_path)
            if loaded is not None:
                self._state = loaded
            self._state.offset = self._initial_offset(me, loaded)
            logger.info(
                "Poll offset=%s (next_update_id=%s, sessions=%s)",
                self._state.offset,
                (me.get("result") or {}).get("next_update_id"),
                len(self._state.sessions),
            )
            self._persist()

            sync_task: asyncio.Task[None] | None = None
            use_matrix_sync = os.environ.get("SETKA_BOTCREATOR_MATRIX_SYNC", "0").strip().lower() in (
                "1",
                "true",
                "yes",
            )
            if use_matrix_sync and matrix_auth:
                sync_client = SetkaBotMatrixSync(
                    self._config.homeserver,
                    matrix_auth,
                    session=client._session_or_raise(),
                )
                sync_task = asyncio.create_task(
                    self._run_matrix_sync(sync_client),
                    name="setka-matrix-sync",
                )
                logger.info("Matrix /sync enabled (SETKA_BOTCREATOR_MATRIX_SYNC=1)")
            elif use_matrix_sync:
                logger.warning("Matrix /sync requested but login failed — getUpdates only")
            else:
                logger.info(
                    "Matrix /sync off (default) — getUpdates + MAS token via login refresh"
                )

            try:
                try:
                    await self._api.accept_invites()
                except Exception as e:
                    logger.warning("Initial acceptInvites failed: %s", e)
                last_invite_check = time.monotonic()

                while True:
                    try:
                        now = time.monotonic()
                        if now - last_invite_check >= self._config.invite_interval_sec:
                            last_invite_check = now
                            try:
                                await self._api.accept_invites()
                            except Exception as e:
                                logger.warning("acceptInvites failed: %s", e)

                        updates = await self._api.get_updates(self._state.offset)
                        if updates:
                            logger.info(
                                "Received %s update(s) after offset %s",
                                len(updates),
                                self._state.offset,
                            )

                        for item in updates:
                            update_id = int(item["update_id"])
                            dedup_key = f"u:{update_id}"
                            if self._state.remember_processed(dedup_key):
                                self._state.offset = update_id
                                continue

                            update = item.get("update", {})
                            if "message" in update:
                                await self._on_message(update["message"])
                            elif "callback_query" in update:
                                await self._on_callback(update["callback_query"])

                            self._state.offset = update_id
                            self._persist()
                    except TransientSetkaBotError as e:
                        logger.warning("Homeserver unavailable, retrying: %s", e)
                        await asyncio.sleep(5)
                        continue
                    except Exception as e:
                        logger.exception("Poll loop error: %s", e)
                    await asyncio.sleep(self._config.poll_interval_sec)
            finally:
                if sync_task is not None:
                    sync_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await sync_task

    async def _on_callback(self, query: dict[str, Any]) -> None:
        """Legacy callback_query updates — treat data as slash command."""
        user_id = query.get("from", {}).get("user_id")
        chat_id = query.get("chat_id")
        data = str(query.get("data") or "").strip()
        query_id = str(query.get("id") or "")
        if not user_id or not chat_id:
            return
        if query_id and self._state.remember_processed(f"cb:{query_id}"):
            return
        command = data if data.startswith("/") else f"/{data}"
        await self._on_message(
            {
                "from": {"user_id": user_id},
                "chat_id": chat_id,
                "message_id": f"cb:{query_id}",
                "msgtype": "m.text",
                "text": command,
            }
        )

    async def _handle_slash_command(
        self,
        chat_id: str,
        user_id: str,
        command: str,
        args: str,
    ) -> tuple[bool, bool]:
        """Return (handled, replied_ok)."""
        state = self._session(user_id)
        replied = False
        if command == "/start":
            self._reset_wizard(user_id, chat_id)
            replied = await self._cmd_help(chat_id)
        elif command == "/help":
            if state.step:
                replied = await self._reply(
                    chat_id,
                    f"{self._wizard_busy_hint(state.step)}\n\nНажмите /cancel или продолжите ответ.",
                    replace=False,
                )
            else:
                replied = await self._cmd_help(chat_id)
        elif command == "/api":
            replied = await self._cmd_api(chat_id)
        elif command == "/cancel":
            state.step = None
            state.draft.clear()
            self._persist()
            replied = await self._reply(chat_id, "Отменено.", replace=False)
        elif command == "/newbot":
            state.step = "await_username"
            state.draft.clear()
            self._state.last_bot_message.pop(chat_id, None)
            self._persist()
            replied = await self._reply(
                chat_id,
                "Введите username бота (латиница, 3–32 символа, без _bot):\n/cancel — отмена",
                replace=False,
            )
        elif command == "/mybots":
            replied = await self._cmd_mybots(chat_id, user_id)
        elif command == "/token":
            replied = await self._cmd_token(chat_id, user_id, args)
        elif command == "/deletebot":
            replied = await self._cmd_delete(chat_id, user_id, args)
        elif command == "/setwebhook":
            replied = await self._cmd_webhook(chat_id, user_id, args)
        elif command == "/setcommands":
            replied = await self._cmd_setcommands(chat_id, user_id, args)
        elif command == "/setname":
            replied = await self._cmd_setname(chat_id, user_id, args)
        elif command == "/setavatar":
            replied = await self._cmd_setavatar(chat_id, user_id, args)
        elif command == "/newkey":
            replied = await self._cmd_newkey(chat_id, user_id, args)
        else:
            return False, False
        return True, replied

    async def _on_message(self, message: dict[str, Any]) -> None:
        user_id = message.get("from", {}).get("user_id")
        chat_id = message.get("chat_id")
        message_id = str(message.get("message_id") or "")
        if not user_id or not chat_id:
            return
        if message_id and self._state.remember_processed(f"m:{message_id}"):
            return

        async with self._user_lock(user_id):
            await self._handle_message_locked(message, user_id, chat_id, message_id)

    async def _handle_message_locked(
        self,
        message: dict[str, Any],
        user_id: str,
        chat_id: str,
        message_id: str,
    ) -> None:
        await self._try_join_room(chat_id)
        state = self._session(user_id)
        msgtype = str(message.get("msgtype") or "m.text")
        text = self._message_text(message)
        replied = False

        if state.step == "await_avatar":
            avatar_url = self._image_mxc_url(message)
            logger.info(
                "await_avatar from %s msgtype=%s url=%s",
                user_id,
                msgtype,
                avatar_url or "(none)",
            )
            if not avatar_url:
                if msgtype == "m.image":
                    replied = await self._reply(
                        chat_id,
                        "Не удалось прочитать фото (нужен незашифрованный ЛС с BotTool). /cancel — отмена.",
                        replace=False,
                    )
                else:
                    replied = await self._reply(
                        chat_id,
                        "Отправьте фото (изображение). /cancel — отмена.",
                        replace=False,
                    )
                await self._finish_turn(chat_id, message_id, replied)
                return
            bot_id = str(state.draft.get("avatar_bot_id") or "")
            username = str(state.draft.get("avatar_username") or "")
            if not bot_id:
                state.step = None
                state.draft.pop("avatar_bot_id", None)
                state.draft.pop("avatar_username", None)
                self._persist()
                replied = await self._reply(
                    chat_id,
                    "Сессия сброшена. Повторите /setavatar <username>.",
                    replace=False,
                )
                await self._finish_turn(chat_id, message_id, replied)
                return
            state.step = None
            self._persist()
            try:
                await self._api.dispatch(
                    user_id,
                    "set_avatar",
                    {"bot_id": bot_id, "avatar_url": avatar_url},
                )
                replied = await self._reply(
                    chat_id,
                    f"Аватар @{username}_bot обновлён.",
                    replace=False,
                    track=False,
                )
            except Exception as e:
                logger.exception("set_avatar failed for bot_id=%s", bot_id)
                replied = await self._reply(chat_id, f"Ошибка: {e}", replace=False)
            state.draft.pop("avatar_bot_id", None)
            state.draft.pop("avatar_username", None)
            self._persist()
            await self._finish_turn(chat_id, message_id, replied)
            return

        if msgtype not in ("m.text", "m.notice"):
            logger.debug("Skip msgtype %s for %s", msgtype, message_id)
            return
        if not text:
            logger.debug("Skip empty m.text: %s", message_id)
            return

        logger.info("m.text from %s in %s: %s", user_id, chat_id, text[:80])

        if text.startswith("/"):
            command = text.split()[0].lower().split("@")[0]
            args = text[len(command) :].strip()
            handled, replied = await self._handle_slash_command(chat_id, user_id, command, args)
            if not handled:
                hint = f"\n{self._wizard_busy_hint(state.step)}" if state.step else ""
                replied = await self._reply(chat_id, f"Команда не найдена. /help{hint}")
            await self._finish_turn(chat_id, message_id, replied)
            return

        if state.step == "await_username":
            username = re.sub(r"_bot$", "", text.lower().strip().lstrip("@").split(":")[0])
            if not USERNAME_RE.match(username):
                replied = await self._reply(
                    chat_id,
                    "Некорректный username (латиница, цифры, _, от 3 символов, без @). Попробуйте снова:",
                    replace=False,
                )
                await self._finish_turn(chat_id, message_id, replied)
                return
            state.draft["username"] = username
            state.step = "await_display_name"
            self._persist()
            replied = await self._reply(
                chat_id,
                f"Username: {username}_bot\nВведите отображаемое имя бота:\n{CANCEL_HINT}",
                replace=False,
            )
            await self._finish_turn(chat_id, message_id, replied)
            return

        if state.step == "await_display_name":
            state.draft["display_name"] = text
            username = str(state.draft.get("username") or "")
            state.step = None
            self._persist()
            replied = False
            display_name = str(state.draft.get("display_name") or "")
            try:
                logger.info("create_bot %s for %s", username, user_id)
                result = await self._try_create_or_adopt_bot(
                    user_id,
                    username,
                    display_name,
                )
                bot = result.get("bot", {})
                token = result.get("token", "")
                matrix_user = result.get("matrix_user", "")
                mp = result.get("matrix_password", "")
                bot_key = result.get("bot_key") or (
                    format_bot_key(matrix_user, mp, token) if mp else ""
                )
                if bot_key and "<MAS_PASSWORD>" not in bot_key:
                    success_text = (
                        f"Готово! {bot.get('bot_user_id')}\n\n"
                        f"Ключ SDK:\n{bot_key}\n\n"
                        f"export SETKA_BOT_KEY='{bot_key}'"
                    )
                else:
                    success_text = (
                        f"Готово! {bot.get('bot_user_id')}\n\n"
                        f"Токен: {token}\n\n"
                        f"/newkey {username} — сгенерировать пароль и полный SETKA_BOT_KEY"
                    )
                note = str(result.get("note") or "").strip()
                if note:
                    success_text = f"{success_text}\n\n{note}"
                replied = await self._reply(
                    chat_id,
                    success_text,
                    replace=False,
                    track=False,
                )
                logger.info("create_bot OK: %s", bot.get("bot_user_id"))
            except Exception as e:
                logger.exception("create_bot failed for %s", username)
                self._reset_wizard(user_id, chat_id)
                replied = await self._reply(
                    chat_id,
                    f"Не удалось создать бота:\n{e}\n\n/newbot — попробовать снова",
                    replace=False,
                )
            else:
                self._reset_wizard(user_id, chat_id)
            await self._finish_turn(chat_id, message_id, replied)
            return

        if state.step:
            replied = await self._reply(
                chat_id,
                self._wizard_busy_hint(state.step),
                replace=False,
            )
        else:
            replied = await self._reply(chat_id, "Используйте /help для списка команд.", replace=False)
        await self._finish_turn(chat_id, message_id, replied)

    async def _cmd_help(self, chat_id: str) -> bool:
        return await self._reply(
            chat_id,
            (
                "Setka BotCreator — управление ботами.\n\n"
                "Создание и список:\n"
                "/newbot — создать бота\n"
                "/mybots — ваши боты\n"
                "/token <username> — новый API-токен\n"
                "/newkey <username> — новый ключ Matrix\n"
                "/deletebot <username> — удалить бота\n\n"
                "Настройка:\n"
                "/setname <username> <имя>\n"
                "/setavatar <username> — затем отправьте фото\n"
                "/setwebhook <username> <url|off>\n"
                "/setcommands <username> start:Описание help:Помощь\n\n"
                "/api — SDK и Bot API\n"
                "/cancel — отмена шага\n"
                "/help — эта справка"
            ),
            reply_markup={
                "inline_keyboard": [
                    [{"text": "Создать бота", "callback_data": "/newbot"}],
                    [{"text": "Мои боты", "callback_data": "/mybots"}],
                    [{"text": "Bot API", "callback_data": "/api"}],
                ]
            },
        )

    async def _cmd_api(self, chat_id: str) -> bool:
        base = self._config.homeserver.rstrip("/")
        return await self._reply(chat_id, BOT_API_GUIDE.format(base=base))

    async def _cmd_mybots(self, chat_id: str, user_id: str) -> bool:
        try:
            data = await self._api.dispatch(user_id, "list_bots", {})
            bots = data.get("bots", [])
            if not bots:
                return await self._reply(chat_id, "У вас пока нет ботов. /newbot")
            lines = ["Ваши боты:"]
            for bot in bots:
                lines.append(
                    f"• {bot.get('display_name')} (@{bot.get('username')}) — {bot.get('bot_user_id')}"
                )
            return await self._reply(chat_id, "\n".join(lines))
        except Exception as e:
            return await self._reply(chat_id, f"Ошибка: {e}")

    async def _find_bot_id(self, user_id: str, username: str) -> str | None:
        data = await self._api.dispatch(user_id, "list_bots", {})
        username = re.sub(r"_bot$", "", username.lower())
        for bot in data.get("bots", []):
            if str(bot.get("username", "")).lower() == username:
                return str(bot.get("bot_id"))
        return None

    async def _try_create_or_adopt_bot(
        self,
        user_id: str,
        username: str,
        display_name: str,
    ) -> dict[str, Any]:
        params = {"username": username, "display_name": display_name}
        try:
            return await self._api.dispatch(user_id, "create_bot", params)
        except Exception as create_err:
            create_msg = str(create_err)
            if any(
                token in create_msg.lower()
                for token in (
                    "already taken",
                    "already registered",
                    "user_in_use",
                    "not found — create in mas",
                )
            ):
                logger.warning("create_bot failed for %s (%s), trying adopt_bot", username, create_err)
                try:
                    return await self._api.dispatch(user_id, "adopt_bot", params)
                except Exception as adopt_err:
                    raise RuntimeError(f"{create_msg}\n/adopt: {adopt_err}") from adopt_err
            raise

    async def _cmd_token(self, chat_id: str, user_id: str, args: str) -> bool:
        if not args:
            return await self._reply(chat_id, "Использование: /token <username>")
        try:
            bot_id = await self._find_bot_id(user_id, args.split()[0])
            if not bot_id:
                return await self._reply(chat_id, "Бот не найден.")
            result = await self._api.dispatch(user_id, "regenerate_token", {"bot_id": bot_id})
            token = str(result.get("token") or "")
            mx_user = str(result.get("matrix_user") or args.split()[0])
            return await self._reply(
                chat_id,
                (
                    f"Новый setka-токен:\n{token}\n\n"
                    f"SETKA_BOT_KEY={mx_user}:<ваш_MAS_пароль>:{token}\n"
                    f"(пароль не менялся; /newkey — новый пароль MAS)"
                ),
            )
        except Exception as e:
            return await self._reply(chat_id, f"Ошибка: {e}")

    async def _cmd_newkey(self, chat_id: str, user_id: str, args: str) -> bool:
        if not args:
            return await self._reply(chat_id, "Использование: /newkey <username>")
        try:
            bot_id = await self._find_bot_id(user_id, args.split()[0])
            if not bot_id:
                return await self._reply(chat_id, "Бот не найден.")
            result = await self._api.dispatch(user_id, "regenerate_matrix_password", {"bot_id": bot_id})
            mp = str(result.get("matrix_password") or "")
            mx_user = str(result.get("matrix_user") or "")
            return await self._reply(
                chat_id,
                (
                    f"Новый пароль MAS для {result.get('bot_user_id')}:\n{mp}\n\n"
                    f"SETKA_BOT_KEY={mx_user}:{mp}:<ваш_setka_токен>\n"
                    f"(setka-токен не менялся; /token — новый setka_…)"
                ),
            )
        except Exception as e:
            return await self._reply(chat_id, f"Ошибка: {e}")

    async def _cmd_setname(self, chat_id: str, user_id: str, args: str) -> bool:
        parts = args.split(maxsplit=1)
        if len(parts) < 2:
            return await self._reply(chat_id, "Использование: /setname <username> <отображаемое имя>")
        username, display_name = parts[0], parts[1].strip()
        try:
            bot_id = await self._find_bot_id(user_id, username)
            if not bot_id:
                return await self._reply(chat_id, "Бот не найден.")
            await self._api.dispatch(
                user_id,
                "update_bot",
                {"bot_id": bot_id, "display_name": display_name},
            )
            return await self._reply(chat_id, f"Имя бота обновлено: {display_name}")
        except Exception as e:
            return await self._reply(chat_id, f"Ошибка: {e}")

    async def _cmd_setavatar(self, chat_id: str, user_id: str, args: str) -> bool:
        username = args.split()[0] if args.strip() else ""
        if not username:
            return await self._reply(chat_id, "Использование: /setavatar <username>")
        try:
            bot_id = await self._find_bot_id(user_id, username)
            if not bot_id:
                return await self._reply(chat_id, "Бот не найден.")
            state = self._session(user_id)
            state.step = "await_avatar"
            state.draft["avatar_bot_id"] = bot_id
            state.draft["avatar_username"] = re.sub(r"_bot$", "", username.lower())
            self._persist()
            return await self._reply(
                chat_id,
                f"Отправьте фото для @{state.draft['avatar_username']}_bot.\n/cancel — отмена.",
                replace=False,
            )
        except Exception as e:
            return await self._reply(chat_id, f"Ошибка: {e}")

    async def _cmd_delete(self, chat_id: str, user_id: str, args: str) -> bool:
        if not args:
            return await self._reply(chat_id, "Использование: /deletebot <username>")
        try:
            bot_id = await self._find_bot_id(user_id, args.split()[0])
            if not bot_id:
                return await self._reply(chat_id, "Бот не найден.")
            await self._api.dispatch(user_id, "delete_bot", {"bot_id": bot_id})
            return await self._reply(chat_id, "Бот удалён.")
        except Exception as e:
            return await self._reply(chat_id, f"Ошибка: {e}")

    async def _cmd_webhook(self, chat_id: str, user_id: str, args: str) -> bool:
        parts = args.split(maxsplit=1)
        if len(parts) < 2:
            return await self._reply(chat_id, "Использование: /setwebhook <username> <https-url|off>")
        username, url_raw = parts[0], parts[1].strip()
        url = None if url_raw.lower() in ("off", "none", "null") else url_raw
        try:
            bot_id = await self._find_bot_id(user_id, username)
            if not bot_id:
                return await self._reply(chat_id, "Бот не найден.")
            await self._api.dispatch(user_id, "set_webhook", {"bot_id": bot_id, "url": url})
            return await self._reply(chat_id, "Webhook обновлён.")
        except Exception as e:
            return await self._reply(chat_id, f"Ошибка: {e}")

    async def _cmd_setcommands(
        self,
        chat_id: str,
        user_id: str,
        args: str,
    ) -> bool:
        parts = args.split(maxsplit=1)
        if len(parts) < 2:
            return await self._reply(
                chat_id,
                "Использование: /setcommands <username> start:Старт help:Помощь",
            )
        username, commands_raw = parts[0], parts[1]
        commands: list[dict[str, str]] = []
        for chunk in commands_raw.split():
            if ":" not in chunk:
                continue
            command, description = chunk.split(":", 1)
            commands.append({"command": command.lstrip("/"), "description": description})
        try:
            bot_id = await self._find_bot_id(user_id, username)
            if not bot_id:
                return await self._reply(chat_id, "Бот не найден.")
            await self._api.dispatch(
                user_id,
                "set_commands",
                {"bot_id": bot_id, "commands": commands},
            )
            return await self._reply(chat_id, f"Команды обновлены ({len(commands)}).")
        except Exception as e:
            return await self._reply(chat_id, f"Ошибка: {e}")

def main() -> None:
    config = Config.from_env()
    asyncio.run(BotCreatorApp(config).run())


if __name__ == "__main__":
    main()
