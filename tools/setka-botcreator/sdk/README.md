# setka-bot — Python SDK

© S/Group. Homeserver: **matrix.setka-matrix.ru** (константа в SDK).

Библиотека для написания ботов на Setka Matrix Bot API — в стиле Telegram Bot API (`getUpdates`, `sendMessage`), с поддержкой E2EE через `matrix-nio`.

---

## Установка

### Из репозитория (разработка)

```bash
cd tools/setka-botcreator
pip install -r requirements.txt
pip install -e sdk/
```

### Из wheel / PyPI

```bash
pip install setka-bot
pip install "setka-bot[e2e]"   # E2EE (Megolm) — нужен libolm 3.x
```

Debian/Ubuntu:

```bash
sudo apt install libolm3 libolm-dev
pip install "setka-bot[e2e]"
```

---

## Создание бота

1. Setka Web → **Настройки → BotCreator** → открыть `@bottool_bot`
2. `/newbot` — мастер создания
3. Сохранить строку ключа:

```
mybot_bot:пароль_MAS:setka_xxxxxxxx
```

```bash
export SETKA_BOT_KEY='mybot_bot:пароль_MAS:setka_xxxxxxxx'
python examples/echo_bot.py
```

Формат: `LOGIN:PASSWORD:SETKATOKEN` — пароль может содержать `:`, парсер ищет последний `:setka_`.

| Часть | Что это |
|-------|---------|
| `LOGIN` | localpart (`mybot_bot`) |
| `PASSWORD` | пароль MAS, **не** `mat_…` access token |
| `SETKATOKEN` | `setka_…` из BotCreator |

---

## Минимальный бот

```python
import asyncio
import aiohttp
from setka_bot import SetkaBot, SetkaBotClient

async def main():
    async with aiohttp.ClientSession() as http:
        bot = SetkaBot.from_env(http)

        async def on_message(msg: dict) -> None:
            text = SetkaBotClient.message_text(msg)
            if not text:
                return
            chat_id = msg["chat_id"]
            if text in ("/start", "/help"):
                await bot.send_message(chat_id, "Привет! /ping — проверка.")
            elif text == "/ping":
                await bot.send_message(chat_id, "pong")
            else:
                await bot.send_message(chat_id, text)

        await bot.run(on_message)

asyncio.run(main())
```

`SetkaBot.run()`:

- `acceptInvites` при старте + каждые 30 с;
- параллельно **getUpdates** и **Matrix /sync** (E2EE через matrix-nio);
- дедупликация по `message_id` (сохраняется на диск).

---

## ЛС, группы, команды

| Режим | Как бот получает сообщения |
|--------|----------------------------|
| ЛС | все `m.text` |
| Группа (открытая) | `/команда` или `ping` без `@` — getUpdates |
| Группа (E2EE) | matrix-nio расшифровывает Megolm в `/sync` |
| Группа + mention | `@mybot_bot /cmd` или pill `mybot_bot: /cmd` |

### Парсинг команд в группе

```python
from setka_bot import parse_bot_command, prepare_incoming_text

BOT_MXID = "@mybot_bot:matrix.setka-matrix.ru"

async def on_message(msg: dict) -> None:
    raw = str(msg.get("text") or msg.get("body") or "")
    is_group = "..."  # по room id или API
    text = prepare_incoming_text(raw, BOT_MXID, group=is_group)
    cmd, args = parse_bot_command(text, group=is_group)
    if cmd == "/ping":
        await bot.send_message(msg["chat_id"], "pong")
```

См. `examples/group_bot.py`.

---

## Кнопки (inline keyboard)

```python
await bot.send_message(
    chat_id,
    "Выберите:",
    reply_markup={
        "inline_keyboard": [
            [{"text": "Пинг", "callback_data": "/ping"}],
        ]
    },
)
```

В Setka Web нажатие отправляет `callback_data` как обычное сообщение.

---

## API

| Символ | Назначение |
|--------|------------|
| `SetkaBot` | рантайм: `run()`, `send_message()`, `accept_invites()` |
| `SetkaBotClient` | HTTP: `get_me`, `get_updates`, `send_message`, `edit_message`, `delete_message` |
| `SetkaBotCredentials` | разобранный ключ |
| `parse_bot_key` / `load_bot_key_from_env` | `LOGIN:PASSWORD:SETKATOKEN` |
| `MatrixAuthManager` | MAS login + auto refresh |
| `SetkaBotMatrixSyncE2EE` | matrix-nio + Megolm (если установлен `[e2e]`) |
| `parse_bot_command`, `prepare_incoming_text`, `message_mentions_bot` | группы и mentions |

Полная HTTP-справка: [docs/API.md](./docs/API.md)

---

## Примеры

| Файл | Описание |
|------|----------|
| `examples/echo_bot.py` | эхо в ЛС, `/help` |
| `examples/group_bot.py` | `/ping` в группе без @, кнопки |

```bash
export SETKA_BOT_KEY='…'
python examples/echo_bot.py
python examples/group_bot.py
```

---

## Переменные окружения

| Переменная | По умолчанию | Описание |
|------------|--------------|----------|
| `SETKA_BOT_KEY` | — | **обязательно** `login:password:setka_…` |
| `SETKA_BOT_STATE_DIR` | `~/.setka-bot` | offset, dedup, `matrix_device_id` |
| `SETKA_BOT_STORE_PATH` | `{STATE_DIR}/setka_store_{user}` | Olm/Megolm store |
| `SETKA_BOT_MATRIX_E2EE` | `1` | `0` — без matrix-nio |
| `SETKA_BOT_MATRIX_SYNC` | `1` | `0` — только getUpdates |
| `SETKA_BOT_GETUPDATES` | `1` | `0` — только matrix-nio sync |
| `SETKA_BOT_INVITE_SEC` | `30` | интервал acceptInvites |
| `SETKA_BOT_MAX_SEEN_IDS` | `5000` | лимит dedup на диске |
| `SETKA_BOT_CLEAR_CRYPTO_STORE` | — | `1` — сброс crypto store при старте |

На сервере (systemd) задайте, например:

```bash
SETKA_BOT_STATE_DIR=/var/lib/mybot
SETKA_BOT_STORE_PATH=/var/lib/mybot/crypto
```

---

## Публикация / разработка

```bash
cd sdk
pip install build twine
python -m build
python -m twine check dist/*
```

См. [PUBLISH.md](./PUBLISH.md), [CHANGELOG.md](./CHANGELOG.md).

Тесты:

```bash
pip install "setka-bot[dev]"
pytest tests/
```
