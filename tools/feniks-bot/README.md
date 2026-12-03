# Feniks

Чат-бот для **matrix.setka-matrix.ru** — в духе **Iris** и **Rose** (Telegram): развлечения, ежедневки, модерация, чистый чат.

© S/Group.

## Регистрация

| | |
|---|---|
| Имя | **Feniks** |
| MXID | `@feniks_bot:matrix.setka-matrix.ru` |
| Создание | `@bottool_bot` → `/newbot` → username `feniks` |

```bash
export SETKA_BOT_KEY='feniks_bot:MAS_PASSWORD:setka_…'
```

Меню команд (bottool):

```
/setcommands feniks start:Старт help:Справка add:В группу ship:Шип pisyun:Писюн rate:Оценка kick:Кик ban:Бан helpfun:Развлечения helpmod:Модерация
```

## Установка

```bash
cd tools/feniks-bot
pip install -r requirements.txt
python run.py
```

## Команды

### Личные сообщения

| Команда | Описание |
|---------|----------|
| `/start`, `/help` | Меню с кнопками |
| `/add`, `/invite` | Как добавить бота в группу |
| `/helpfun` | Список развлечений |
| Все fun-команды | Без упоминания |

### Развлечения (ЛС и группа)

| Команда | Описание |
|---------|----------|
| `/ship @a @b` | Совместимость % |
| `/pisyun` | Ежедневка (1×/день) |
| `/rate [текст]` | Оценка 0–100% (1×/день) |
| `/iq`, `/hack`, `/coffee` | Ежедневки |
| `/kiss`, `/hug`, `/marry`, `/divorce` | @user |
| `/roast`, `/compliment`, `/who` | Шутки |
| `/roll`, `/flip`, `/choose`, `/8ball` | Классика |

### Модерация (только группа, `@feniks_bot`)

| Команда | Описание |
|---------|----------|
| `/kick`, `/ban`, `/unban` | С проверкой прав |
| `/warn` | Предупреждение (нужен mod) |
| `/admins` | Список модераторов |
| `/rules` | Шаблон правил |

**Защита:** если у вас или у бота нет прав — понятная ошибка, без падения.

### Добавление в группу

В ЛС: `/add` — пошаговая инструкция + MXID бота.

Боту для kick/ban нужен **power level ≥ 50** в комнате.

## Поведение

- Команды пользователя **удаляются** после обработки
- Короткие ответы **редактируют** предыдущее сообщение бота
- `/help` с кнопками — отдельное сообщение

## systemd

См. `debian/feniks-bot.service` и `debian/feniks-bot.env.example`.
