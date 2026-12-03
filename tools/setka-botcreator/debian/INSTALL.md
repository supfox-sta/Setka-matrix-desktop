# Установка BotCreator на Debian

## 1. Synapse (2 файла + server.py)

См. [../synapse/README.md](../synapse/README.md).

**Обязательно** добавьте `"setka_bots"` в `REQUIRED_ON_BACKGROUND_TASK_STARTUP` в `synapse/server.py` — без этого бот не видит сообщения.

Кратко (файлы можно положить в `/opt/setka-botcreator/synapse/...` — см. [MANUAL-DEPLOY.md](MANUAL-DEPLOY.md)):

```bash
SYNAPSE_ROOT="$(python3 -c 'import synapse, pathlib; print(pathlib.Path(synapse.__file__).parent)')"
sudo cp /opt/setka-botcreator/synapse/handlers/setka_bots.py "$SYNAPSE_ROOT/handlers/"
sudo cp /opt/setka-botcreator/synapse/rest/client/setka_bots.py "$SYNAPSE_ROOT/rest/client/"
grep setka_bots "$SYNAPSE_ROOT/server.py"   # если пусто — добавить в REQUIRED_ON_BACKGROUND_TASK_STARTUP
```

Добавьте в окружение **Synapse** (systemd override или `/etc/default/matrix-synapse`):

```bash
SETKA_BOTCREATOR_SERVICE_TOKEN=$(openssl rand -hex 32)
```

Сохраните значение — оно же пойдёт в env бота.

```bash
sudo systemctl restart matrix-synapse
```

## 2. Создать Matrix-бота @bottool_bot

1. **MAS** (пользователь + пароль):

```bash
/opt/mas/mas-cli --config "$CONFIG" manage register-user --yes bottool_bot \
  --password '…' --ignore-password-complexity --display-name 'BotCreator'
```

2. **Setka** — если MXID уже есть (MAS), привязать и получить `setka_…`:

```bash
curl -sS -X POST 'https://matrix.setka-matrix.ru/_matrix/client/v3/setka/botcreator/adopt' \
  -H "Authorization: Bearer $SETKA_BOTCREATOR_SERVICE_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{
    "owner_user_id": "@you:matrix.setka-matrix.ru",
    "username": "bottool",
    "display_name": "BotTool"
  }' | jq .
```

## 3. Установить Python-бота

```bash
sudo useradd --system --home /opt/setka-botcreator --shell /usr/sbin/nologin setka-botcreator 2>/dev/null || true

sudo mkdir -p /opt/setka-botcreator
sudo cp -r botcreator.py requirements.txt sdk /opt/setka-botcreator/
sudo chown -R setka-botcreator:setka-botcreator /opt/setka-botcreator

# venv и pip — от имени setka-botcreator (не sudo pip / не root venv)
sudo -u setka-botcreator python3 -m venv /opt/setka-botcreator/venv
sudo -u setka-botcreator /opt/setka-botcreator/venv/bin/pip install -r /opt/setka-botcreator/requirements.txt

sudo cp debian/setka-botcreator.env /etc/setka-botcreator.env
sudo sed -i 's/\r$//' /etc/setka-botcreator.env
sudo nano /etc/setka-botcreator.env   # токен бота + service token
sudo chmod 600 /etc/setka-botcreator.env
sudo chown root:root /etc/setka-botcreator.env

sudo cp debian/setka-botcreator.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now setka-botcreator
```

`state.json` пишется в `/var/lib/setka-botcreator/` (создаётся systemd `StateDirectory`).

### Если уже установлено и в логах `Permission denied: state.tmp`

```bash
sudo cp debian/fix-permissions.sh /opt/setka-botcreator/
sudo sed -i 's/\r$//' /opt/setka-botcreator/fix-permissions.sh
sudo chmod +x /opt/setka-botcreator/fix-permissions.sh
sudo /opt/setka-botcreator/fix-permissions.sh

# обновить env (путь state)
grep SETKA_BOTCREATOR_STATE /etc/setka-botcreator.env
# должно быть: SETKA_BOTCREATOR_STATE=/var/lib/setka-botcreator/state.json
sudo sed -i 's|SETKA_BOTCREATOR_STATE=.*|SETKA_BOTCREATOR_STATE=/var/lib/setka-botcreator/state.json|' /etc/setka-botcreator.env

sudo systemctl daemon-reload
sudo systemctl restart setka-botcreator
sudo journalctl -u setka-botcreator -n 20
```

Не должно быть `Permission denied` при старте.

## 4. Проверка API (если 503 / HTML вместо JSON)

```bash
TOKEN='setka_...'   # из /etc/setka-botcreator.env

curl -sS -D- "https://matrix.setka-matrix.ru/_matrix/client/v3/setka/bot/api/${TOKEN}/getMe" | head -20
```

Ожидается `HTTP/2 200` и JSON `{"ok":true,"result":{...}}`.

Если **503 + text/html** — Synapse ещё стартует или nginx не проксирует на Synapse.  
Подождите 30 с после `systemctl restart matrix-synapse` или проверьте `systemctl status matrix-synapse`.

Ошибка в **23:03:22** у вас совпала с рестартом Synapse в **23:03:20** — это нормальная гонка при старте.

## 5. Завис мастер /newbot или дубли команд после рестарта

Обновите `botcreator.py` и `setka_bots.py` (getMe → `next_update_id`), перезапустите службы.

Если мастер «завис» — в чате с ботом: `/cancel`, затем `/newbot`.

Сброс очереди обновлений (осторожно, пропустит непрочитанные):

```bash
sudo rm -f /var/lib/setka-botcreator/state.json
sudo systemctl restart setka-botcreator
```

## 6. Бот не видит текст, но кнопки работают

Кнопки идут через `POST /setka/bot/callback` (напрямую в очередь). Текст — через Matrix `m.room.message`, который в **зашифрованных** комнатах Synapse не читает.

Нужно обновить **Synapse** (`setka_bots.py`, `setka_bots rest`) и **Web** (relay `POST /setka/bot/message`), либо включить Matrix `/sync` в `botcreator.py` (как [matrix-bot-sdk](https://turt2live.github.io/matrix-bot-sdk/tutorial-bot.html)).

После деплоя в логе бота при `/help`:

```
Received 1 update(s) after offset …
Message from @user: /help
```

## 7. Бот не видит сообщения (getUpdates пустой)

По шагам на сервере:

```bash
# 1) server.py — есть setka_bots?
SYNAPSE_ROOT="$(python3 -c 'import synapse, pathlib; print(pathlib.Path(synapse.__file__).parent)')"
grep setka_bots "$SYNAPSE_ROOT/server.py" || echo "НЕТ — добавьте в REQUIRED_ON_BACKGROUND_TASK_STARTUP"

# 2) хук зарегистрировался?
sudo journalctl -u matrix-synapse --since "10 min ago" | grep -i "Setka bots"

# 3) после /help в ЛС с ботом — очередь в Synapse?
TOKEN='setka_...'   # из /etc/setka-botcreator.env
curl -sS "https://matrix.setka-matrix.ru/_matrix/client/v3/setka/bot/api/${TOKEN}/getMe" | python3 -m json.tool
# смотрите pending_updates и next_update_id

sudo journalctl -u matrix-synapse --since "2 min ago" | grep "queued message"

# 4) state пишется?
grep SETKA_BOTCREATOR_STATE /etc/setka-botcreator.env
# /var/lib/setka-botcreator/state.json — без Permission denied в journalctl
```

В логе бота после `/help` должно появиться: `Received 1 update(s) after offset ...` и `m.text from @user: /help`.

**MAS / OAuth:** автоматически созданный Matrix-токен может быть отклонён (`M_UNKNOWN_TOKEN`). Тогда бот работает через **getUpdates** (Synapse кладёт `m.text` в очередь). `/sync` опционален — задайте `SETKA_BOTCREATOR_MATRIX_ACCESS_TOKEN` вручную, если нужен.

## 8. Проверка службы

```bash
sudo systemctl status setka-botcreator
sudo journalctl -u setka-botcreator -f
```

В клиенте: **Настройки → BotCreator → Открыть @bottool_bot** или `/start` в ЛС с `@bottool_bot:matrix.setka-matrix.ru`.

## 9. Обновление

```bash
sudo cp botcreator.py requirements.txt /opt/setka-botcreator/
sudo cp -r sdk /opt/setka-botcreator/
sudo chown -R setka-botcreator:setka-botcreator /opt/setka-botcreator
sudo -u setka-botcreator /opt/setka-botcreator/venv/bin/pip install -r /opt/setka-botcreator/requirements.txt
sudo systemctl restart setka-botcreator
```
