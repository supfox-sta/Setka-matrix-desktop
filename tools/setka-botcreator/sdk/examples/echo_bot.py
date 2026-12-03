#!/usr/bin/env python3
"""Echo bot — one env var: SETKA_BOT_KEY=login:password:setka_…"""

from __future__ import annotations

import asyncio
import logging
import os

import aiohttp

from setka_bot import SetkaBot, SetkaBotClient, load_bot_key_from_env

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("echo-bot")

KNOWN = {"/start", "/help"}


async def main() -> None:
    creds = load_bot_key_from_env()
    logger.info("Bot %s_bot on %s", creds.matrix_user, creds.homeserver)

    async with aiohttp.ClientSession() as http:
        bot = SetkaBot(creds, session=http)

        async def on_message(msg: dict) -> None:
            text = SetkaBotClient.message_text(msg)
            if not text:
                return
            chat_id = msg["chat_id"]
            cmd = text.split()[0].lower() if text.startswith("/") else ""
            if cmd and cmd not in KNOWN:
                await bot.send_message(chat_id, "Команда не найдена.")
            elif text in ("/start", "/help"):
                await bot.send_message(
                    chat_id,
                    "Echo-бот Setka.\n"
                    "ЛС — любой текст.\n"
                    "Группа — @mybot_bot /команда\n"
                    "/help — справка",
                )
            else:
                await bot.send_message(chat_id, text)

        await bot.run(on_message, use_matrix_sync=True)


if __name__ == "__main__":
    if not os.environ.get("SETKA_BOT_KEY"):
        raise SystemExit("Set SETKA_BOT_KEY=login:password:setka_…")
    asyncio.run(main())
