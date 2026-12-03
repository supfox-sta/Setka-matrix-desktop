# Synapse: какие файлы копировать

Для BotCreator / Bot API нужны **2 файла + правка server.py** (иначе бот не получает сообщения):

## Обязательно: `server.py`

В `synapse/server.py` в список `REQUIRED_ON_BACKGROUND_TASK_STARTUP` добавьте **`"setka_bots"`**:

```python
REQUIRED_ON_BACKGROUND_TASK_STARTUP = [
    "admin",
    ...
    "setka_sydent",
    "setka_bots",   # <-- без этого on_new_event не регистрируется на worker
    ...
]
```

Без этой строки хук `on_new_event` не стартует на процессе, который пишет события в БД — `getUpdates` всегда пустой.

Проверка после рестарта Synapse:

```bash
sudo journalctl -u matrix-synapse --since "2 min ago" | grep -i "Setka bots"
# Ожидается: "Setka bots: on_new_event hook and invite reconcile registered"
```

После отправки `/help` боту:

```bash
sudo journalctl -u matrix-synapse --since "1 min ago" | grep "queued message"
```

---

## Файлы для копирования

| Файл | Куда на сервере |
|------|-----------------|
| `handlers/setka_bots.py` | `.../site-packages/synapse/handlers/setka_bots.py` |
| `rest/client/setka_bots.py` | `.../site-packages/synapse/rest/client/setka_bots.py` |

## Где лежит site-packages на Debian

Обычно один из путей:

```text
/opt/venvs/matrix-synapse/lib/python3.11/site-packages/synapse/
/usr/lib/python3/dist-packages/synapse/
/var/lib/matrix-synapse/env/lib/python3.*/site-packages/synapse/
```

Найти точный путь:

```bash
python3 -c "import synapse, pathlib; print(pathlib.Path(synapse.__file__).parent)"
```

## Копирование

С машины разработки (или из этой папки `synapse/`):

```bash
SYNAPSE_ROOT="$(python3 -c 'import synapse, pathlib; print(pathlib.Path(synapse.__file__).parent)')"

sudo cp handlers/setka_bots.py "$SYNAPSE_ROOT/handlers/setka_bots.py"
sudo cp rest/client/setka_bots.py "$SYNAPSE_ROOT/rest/client/setka_bots.py"
sudo sh patch-server.sh   # добавляет setka_bots в REQUIRED_ON_BACKGROUND_TASK_STARTUP

sudo chown root:root "$SYNAPSE_ROOT/handlers/setka_bots.py" "$SYNAPSE_ROOT/rest/client/setka_bots.py"
```

## Переменная окружения для Python-бота

В **unit Synapse** (или `/etc/default/matrix-synapse`) добавьте:

```bash
SETKA_BOTCREATOR_SERVICE_TOKEN=<случайная_строка_32+_символов>

# MAS (auth.setka-matrix.ru) — для сброса паролей ботов
SETKA_MAS_URL=https://auth.setka-matrix.ru
# Вариант A: personal access token с scope urn:mas:admin
SETKA_MAS_ADMIN_TOKEN=<pat>
# Вариант B: OAuth client (client_credentials + urn:mas:admin)
# SETKA_MAS_CLIENT_ID=...
# SETKA_MAS_CLIENT_SECRET=...
```

Сгенерировать:

```bash
openssl rand -hex 32
```

Тот же токен потом укажите в `/etc/setka-botcreator.env` для службы бота.

## Автовступление ботов в комнаты

Три механизма (работают вместе):

1. **Мгновенно** — хук `on_new_event` при новом `m.room.member` invite.
2. **Зависшие инвайты** — `POST /setka/bot/api/{token}/acceptInvites` (бот сам принимает все pending).
3. **Фон** — Synapse каждые 30 с проверяет pending invites для всех Setka-ботов.

Для `@bottool_bot` после входа отправляется приветствие с кнопками.

Служба `setka-botcreator` вызывает `acceptInvites` при старте и каждые 15 с (`SETKA_BOTCREATOR_INVITE_SEC`).

Без этого патча Python-сервис только опрашивает `getUpdates` и **не видит** сообщения, пока бот не в комнате.

## После замены файлов

```bash
sudo cp handlers/setka_bots.py "$SYNAPSE_ROOT/handlers/setka_bots.py"
sudo cp rest/client/setka_bots.py "$SYNAPSE_ROOT/rest/client/setka_bots.py"
sudo systemctl restart matrix-synapse

# Должна появиться строка при старте:
sudo journalctl -u matrix-synapse --since "1 min ago" | grep -i "Setka bots"
```

Обновите и перезапустите Python-бота:

```bash
sudo cp /path/to/botcreator.py /opt/setka-botcreator/
sudo systemctl restart setka-botcreator
```

Проверка acceptInvites (токен бота из БД):

```bash
curl -s -X POST "https://matrix.setka-matrix.ru/_matrix/client/v3/setka/bot/api/$BOT_TOKEN/acceptInvites" \
  -H "Content-Type: application/json" -d '{}'
```

Проверка (с Matrix access token пользователя):

```bash
curl -s -H "Authorization: Bearer $ACCESS_TOKEN" \
  "https://matrix.setka-matrix.ru/_matrix/client/v3/setka/bots"
```

## Таблицы БД

Создаются автоматически при первом запросе (`CREATE TABLE IF NOT EXISTS`), в том числе `setka_bot_meta` для команд и клавиатур.

## Регистрация servlets

Менять `server.py` / `rest/__init__.py` **не нужно**, если у вас уже работал `GET /setka/bots`. Новые эндпоинты регистрируются в том же `register_servlets()` внутри обновлённого `setka_bots.py`.
