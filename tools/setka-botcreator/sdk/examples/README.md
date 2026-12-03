# Примеры setka-bot

После установки SDK:

```bash
export SETKA_BOT_KEY='mybot_bot:password:setka_…'
```

## echo_bot.py

Эхо в личке, `/help`.

```bash
python examples/echo_bot.py
```

## group_bot.py

Группа: `/ping`, `ping` без @, кнопки. ЛС: любой текст.

```bash
python examples/group_bot.py
```

Добавьте бота в группу через BotCreator (`/add` в личке с ботом) или пригласите `@mybot_bot` в комнату.
