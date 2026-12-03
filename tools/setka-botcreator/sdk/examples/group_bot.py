#!/usr/bin/env python3
"""
Пример бота для групп: /ping или ping без @mention.

export SETKA_BOT_KEY='mybot_bot:password:setka_…'
python examples/group_bot.py
"""

from __future__ import annotations

import asyncio
import logging
import os
from urllib.parse import urlparse

import aiohttp

from setka_bot import (
    SetkaBot,
    SetkaBotClient,
    load_bot_key_from_env,
    parse_bot_command,
    prepare_incoming_text,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("group-bot")

HELP = (
    "Setka group bot.\n\n"
    "ЛС — любой текст, отвечу эхом.\n"
    "Группа — команда без @:\n"
    "  /ping — проверка\n"
    "  /whoami — кто написал\n"
    "  /help — справка"
)


def bot_mxid(creds) -> str:
    host = urlparse(creds.homeserver).hostname or "matrix.setka-matrix.ru"
    localpart = creds.matrix_user.lstrip("@").split(":")[0]
    return f"@{localpart}:{host}"


async def main() -> None:
    creds = load_bot_key_from_env()
    bot_id = bot_mxid(creds)
    logger.info("Starting %s on %s", bot_id, creds.homeserver)

    async with aiohttp.ClientSession() as http:
        bot = SetkaBot(creds, session=http)
        dm_cache: dict[str, bool] = {}

        async def is_dm(chat_id: str) -> bool:
            if chat_id not in dm_cache:
                # Простая эвристика: DM room id не содержит двоеточий в localpart части после !
                dm_cache[chat_id] = chat_id.count(":") <= 1
            return dm_cache[chat_id]

        async def on_message(msg: dict) -> None:
            raw = SetkaBotClient.message_text(msg)
            if not raw:
                return

            chat_id = msg["chat_id"]
            sender = str((msg.get("from") or {}).get("user_id") or "?")
            group = not await is_dm(chat_id)
            text = prepare_incoming_text(raw, bot_id, group=group)
            cmd, _args = parse_bot_command(text, group=group)

            if cmd in ("/start", "/help"):
                await bot.send_message(
                    chat_id,
                    HELP,
                    reply_markup={
                        "inline_keyboard": [
                            [{"text": "Пинг", "callback_data": "/ping"}],
                            [{"text": "Кто я", "callback_data": "/whoami"}],
                        ]
                    },
                )
            elif cmd == "/ping":
                await bot.send_message(chat_id, "pong")
            elif cmd == "/whoami":
                await bot.send_message(chat_id, f"Вы: {sender}\nКомната: {chat_id}")
            elif cmd:
                await bot.send_message(chat_id, f"Неизвестная команда: {cmd}\n/help")
            elif not group and text:
                await bot.send_message(chat_id, text)

        await bot.run(on_message, use_matrix_sync=True)


if __name__ == "__main__":
    if not os.environ.get("SETKA_BOT_KEY"):
        raise SystemExit("Set SETKA_BOT_KEY=login:password:setka_…")
    asyncio.run(main())
