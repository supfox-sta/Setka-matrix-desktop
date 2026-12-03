# Setka Bot API

HTTP API для ботов на **matrix.setka-matrix.ru**.  
© S/Group.

Документация для разработчиков: создание бота, ключ SDK, входящие сообщения, отправка, кнопки, E2EE.

---

## Быстрый старт

1. Откройте чат с `@bottool_bot:matrix.setka-matrix.ru` (Setka Web → Настройки → BotCreator).
2. Отправьте `/newbot` и пройдите мастер.
3. Сохраните **одну строку** — ключ SDK:

```
mybot_bot:xK9f2aB…:setka_AbCdEf…
```

4. Запустите бота:

```bash
export SETKA_BOT_KEY='mybot_bot:пароль:setka_…'
python sdk/examples/echo_bot.py
```

Сервер Matrix зашит в SDK: `https://matrix.setka-matrix.ru`.

---

## Ключ бота (`SETKA_BOT_KEY`)

Формат — **одна строка**, три части через `:`:

```
LOGIN:PASSWORD:SETKATOKEN
```

| Часть | Описание |
|--------|-----------|
| `LOGIN` | localpart Matrix-аккаунта бота (`mybot_bot`) |
| `PASSWORD` | пароль MAS (`m.login.password`) |
| `SETKATOKEN` | Bot API токен (`setka_…`) |

Пример:

```
mybot_bot:SecretMasPass123:setka_7xKpQmN2vR8wYz…
```

**Важно:** access token MAS (`mat_…`) живёт ~5 минут — **не** кладите его в env. SDK сам логинится по паролю и обновляет токен через `refresh_token`.

После `/newbot` BotCreator присылает готовую строку и `export SETKA_BOT_KEY='…'`.

Команды для смены частей ключа:

| Команда | Что меняется |
|---------|----------------|
| `/token <username>` | только `setka_…` (пароль MAS тот же) |
| `/newkey <username>` | только пароль MAS (setka-токен тот же) |

---

## Создание бота (сервер)

При `/newbot` Synapse выполняет:

1. **MAS** — `POST /api/admin/v1/users` (username, displayname)
2. **MAS** — `POST /api/admin/v1/users/{id}/set-password`
3. **Synapse** — `user_type = bot` для `@username_bot:matrix.setka-matrix.ru`
4. Запись в `setka_bots`, выдача `setka_…` и `bot_key`

Требуется в env Synapse:

```bash
SETKA_MAS_URL=https://auth.setka-matrix.ru
SETKA_MAS_ADMIN_TOKEN=…          # scope urn:mas:admin
# или
SETKA_MAS_CLIENT_ID=…
SETKA_MAS_CLIENT_SECRET=…
```

Без MAS — fallback `register_user(..., user_type=bot)` (без отдельного MAS-логина).

### Уже существующий MXID

Если пользователь уже есть в Synapse/MAS:

```http
POST /_matrix/client/v3/setka/botcreator/adopt
Authorization: Bearer <SETKA_BOTCREATOR_SERVICE_TOKEN>
Content-Type: application/json

{"owner_user_id": "@owner:matrix.setka-matrix.ru", "username": "mybot"}
```

Ответ содержит `token` и шаблон `setka_bot_key` — подставьте пароль MAS.

---

## Входящие сообщения

### Личный чат (DM)

Все текстовые сообщения (`m.text`) попадают в очередь `getUpdates`.

### Группа / канал

Команды **без @mention** (если бот в комнате):

```
/ping
ping
```

Также работают упоминания и Element pill:

```
@mybot_bot /kick @user:matrix.setka-matrix.ru
mybot_bot: /ping
```

Бот в `getUpdates` получает текст **без mention** (для `/kick …` — как есть).

Упоминание через `m.mentions.user_ids`, `@mybot_bot` в тексте или pill body.

### E2EE (шифрованные комнаты)

Synapse не видит plaintext зашифрованных событий. **Setka Web** после отправки вызывает relay:

```http
POST /_matrix/client/v3/setka/bot/message
Authorization: Bearer <user access token>
Content-Type: application/json

{
  "bot_user_id": "@mybot_bot:matrix.setka-matrix.ru",
  "event_id": "$abc…",
  "text": "текст сообщения"
}
```

Текст попадает в `getUpdates` так же, как обычный `m.text`.

SDK `SetkaBot.run()` объединяет **getUpdates** и **Matrix /sync** (дедуп по `message_id`).

---

## Bot API

Базовый URL (токен в пути, Matrix access token **не** нужен):

```
https://matrix.setka-matrix.ru/_matrix/client/v3/setka/bot/api/{setka_token}/
```

Все ответы — JSON с полем `"ok": true` при успехе.

### getMe

```http
GET …/getMe
```

Ответ:

```json
{
  "ok": true,
  "result": {
    "id": "uuid",
    "username": "mybot",
    "display_name": "My Bot",
    "bot_user_id": "@mybot_bot:matrix.setka-matrix.ru",
    "is_bot": true,
    "next_update_id": 42,
    "pending_updates": 10
  }
}
```

### getUpdates

```http
GET …/getUpdates?offset=0&limit=100
```

| Параметр | Описание |
|----------|----------|
| `offset` | последний **обработанный** `update_id` (старт с `0`) |
| `limit` | макс. записей за запрос (1–100) |

Ответ:

```json
{
  "ok": true,
  "result": [
    {
      "update_id": 1,
      "update": {
        "message": {
          "message_id": "$eventId",
          "chat_id": "!room:matrix.setka-matrix.ru",
          "date": 1710000000000,
          "from": {"user_id": "@alice:matrix.setka-matrix.ru"},
          "text": "/help",
          "body": "/help",
          "msgtype": "m.text"
        }
      }
    }
  ]
}
```

Поля сообщения:

| Поле | Описание |
|------|----------|
| `message_id` | Matrix event id |
| `chat_id` | room id |
| `from.user_id` | отправитель |
| `text` / `body` | текст для обработки |
| `raw_text` | исходный текст (если mention убран) |

### sendMessage

```http
POST …/sendMessage
Content-Type: application/json

{
  "chat_id": "!room:matrix.setka-matrix.ru",
  "text": "Привет!",
  "reply_markup": {
    "inline_keyboard": [
      [{"text": "Помощь", "callback_data": "/help"}]
    ]
  }
}
```

`reply_markup` опционален. В Setka Web кнопки отправляют `callback_data` как обычный текст в чат.

Ответ:

```json
{
  "ok": true,
  "result": {
    "message_id": "$newEventId",
    "chat_id": "!room:…",
    "date": 1710000001000
  }
}
```

### editMessage

Редактирует **своё** сообщение (Matrix `m.replace`):

```http
POST …/editMessage
{"chat_id": "!room:…", "message_id": "$old", "text": "Новый текст"}
```

### deleteMessage

Удаляет сообщение (redaction). Свои — всегда; чужие — при правах модератора в комнате:

```http
POST …/deleteMessage
{"chat_id": "!room:…", "message_id": "$target"}
```

### acceptInvites

Принимает все pending-инвайты бота:

```http
POST …/acceptInvites
{}
```

Ответ: `{"ok": true, "result": {"joined": ["!room:…"], "failed": []}}`

### setWebhook / deleteWebhook

```http
POST …/setWebhook
{"url": "https://example.com/hook"}

POST …/deleteWebhook
{}
```

При настроенном webhook каждый update дублируется POST на URL (HTTPS).

---

## BotCreator (чат с @bottool_bot)

| Команда | Описание |
|---------|----------|
| `/start`, `/help` | Справка |
| `/newbot` | Создать бота (wizard) |
| `/mybots` | Список ботов |
| `/token <username>` | Новый `setka_…` токен |
| `/newkey <username>` | Новый пароль MAS |
| `/setname` | Имя бота |
| `/setavatar <username>` | Аватар — затем отправьте фото в чат |
| `/setwebhook`, `/setcommands` | Webhook и меню slash-команд |
| `/deletebot` | Удалить бота |
| `/api` | Краткая справка по API |
| `/cancel` | Отменить шаг мастера |

Публичное меню команд бота (для клиента):

```http
GET /_matrix/client/v3/setka/bot/commands?bot_user_id=@mybot_bot:matrix.setka-matrix.ru
```

---

## Python SDK

```bash
pip install setka-bot
pip install "setka-bot[e2e]"   # E2EE: apt install libolm3 libolm-dev

# или из монорепо:
cd tools/setka-botcreator && pip install -e sdk/

export SETKA_BOT_KEY='mybot_bot:password:setka_…'
```

```python
import asyncio
import aiohttp
from setka_bot import SetkaBot, SetkaBotClient

async def main():
    async with aiohttp.ClientSession() as http:
        bot = SetkaBot.from_env(http)

        async def on_message(msg):
            text = SetkaBotClient.message_text(msg)
            chat_id = msg["chat_id"]
            if text == "/ping":
                await bot.send_message(chat_id, "pong")
            elif text:
                await bot.send_message(chat_id, f"Вы написали: {text}")

        await bot.run(on_message)  # getUpdates + Matrix sync

asyncio.run(main())
```

Подробнее: [sdk/README.md](./sdk/README.md)  
Примеры: `sdk/examples/echo_bot.py`, `sdk/examples/group_bot.py`

---

## Ошибки

| HTTP | Причина |
|------|---------|
| 401 | неверный `setka_…` токен |
| 403 | бот не в комнате |
| 404 | неизвестный method или бот |
| 400 | невалидное тело запроса |

При 502/503 SDK (`TransientSetkaBotError`) делает паузу и повторяет poll.
