"""Удаление команд пользователя и редактирование ответов бота (чистый чат)."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from setka_bot.runner import SetkaBot

logger = logging.getLogger("feniks.tidy")


def _bot_client(bot: SetkaBot):
    # SDK >= 0.1.0 exposes .client; older installs only had ._client.
    return getattr(bot, "client", None) or bot._client


class TidyChat:
    def __init__(
        self,
        bot: SetkaBot,
        *,
        is_dm: Callable[[str], Awaitable[bool]] | None = None,
    ):
        self._bot = bot
        self._client = _bot_client(bot)
        self._last_bot_message: dict[str, str] = {}
        self._is_dm = is_dm

    async def reply(
        self,
        chat_id: str,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
        replace: bool = False,
        track: bool = True,
    ) -> None:
        body = text.strip()
        if not body:
            return

        # Always send a new message — m.replace breaks E2EE DMs and looks wrong in groups.
        replace = False

        try:
            data = await self._bot.send_message(chat_id, body, reply_markup=reply_markup)
        except Exception as e:
            logger.error("send_message failed in %s: %s", chat_id, e)
            raise
        msg_id = str((data.get("result") or {}).get("message_id") or "")
        if track and msg_id:
            self._last_bot_message[chat_id] = msg_id
        logger.info("sent reply to %s (%s chars)", chat_id, len(body))

    async def consume_user(self, chat_id: str, message_id: str) -> None:
        if not message_id:
            return
        try:
            await self._client.delete_message(chat_id, message_id)
        except Exception:
            pass

    def forget_chat(self, chat_id: str) -> None:
        self._last_bot_message.pop(chat_id, None)
