# Setka BotCreator — production checklist

## Архитектура

| Компонент | Роль |
|-----------|------|
| **MAS** (`mas-cli` / agent) | Создание пользователей и паролей (`m.login.password`) |
| **Synapse** `setka_bots` | Очередь getUpdates, relay E2EE, BotCreator dispatch |
| **setka-mas-agent** | HTTP → `mas-cli` на LAN (без OAuth PAT) |
| **bottool** | Wizard `/newbot`, `/newkey`, `/token` |
| **matrix-nio + libolm** | E2EE `/sync` в SDK (Megolm на стороне бота) |
| **Feniks / SDK** | `SETKA_BOT_KEY` + getUpdates (+ optional `/sync`) |

## 1. MAS (обязательно)

Без MAS-аккаунта бот **не залогинится** (`M_FORBIDDEN`).

### Вариант A — агент (рекомендуется, LAN)

На **MAS-сервере**:

```bash
sudo mkdir -p /opt/setka-mas-agent
sudo cp setka-mas-agent/* /opt/setka-mas-agent/
sed -i 's/\r$//' /opt/setka-mas-agent/*.sh
chmod +x /opt/setka-mas-agent/provision-bot.sh

TOKEN="$(openssl rand -hex 32)"
sudo tee /etc/setka-mas-agent.env <<EOF
SETKA_MAS_AGENT_TOKEN=${TOKEN}
SETKA_MAS_AGENT_HOST=10.0.0.50
SETKA_MAS_AGENT_PORT=8765
MAS_CLI=/opt/mas/mas-cli
MAS_CONFIG=/opt/mas/config.yaml
EOF
sudo systemctl enable --now setka-mas-agent
```

На **Synapse**:

```bash
SETKA_MAS_PROVISION_URL=http://10.0.0.50:8765
SETKA_MAS_PROVISION_TOKEN=<тот же TOKEN>
```

### Вариант B — MAS Admin HTTP API

```bash
SETKA_MAS_URL=https://auth.setka-matrix.ru
SETKA_MAS_CLIENT_ID=…
SETKA_MAS_CLIENT_SECRET=…
```

### Ручной фикс одного бота

```bash
/opt/setka-mas-agent/provision-bot.sh fenik 'PASSWORD' 'Display Name'
```

## 2. Synapse

```bash
SYNAPSE_ROOT="$(python3 -c 'import synapse, pathlib; print(pathlib.Path(synapse.__file__).parent)')"
sudo cp synapse/handlers/setka_bots.py "$SYNAPSE_ROOT/handlers/"
sudo cp synapse/rest/client/setka_bots.py "$SYNAPSE_ROOT/rest/client/"
grep setka_bots "$SYNAPSE_ROOT/server.py"  # REQUIRED_ON_BACKGROUND_TASK_STARTUP
```

Env:

```bash
SETKA_BOTCREATOR_SERVICE_TOKEN=<openssl rand -hex 32>
SETKA_MAS_PROVISION_URL=…   # или SETKA_MAS_CLIENT_ID/SECRET
```

## 3. BotCreator (bottool)

См. `debian/INSTALL.md`. Пароль bottool — **MAS password**, не `mat_…` access token.

## 4. E2EE (Megolm) — на стороне бота

Synapse **не расшифровывает** Megolm. SDK использует **matrix-nio** + **libolm**:

```bash
# Debian
sudo apt install libolm3 libolm-dev

# venv бота
pip install "matrix-nio[e2e]>=0.25.2"
# или: pip install -e /opt/setka-botcreator/sdk[e2e]
```

Env (опционально):

```bash
SETKA_BOT_MATRIX_E2EE=1          # по умолчанию включено
SETKA_BOT_STORE_PATH=/var/lib/feniks-bot/crypto  # ключи Olm/Megolm
```

Бот сам ходит в `/sync` с `encryption_enabled=True`, расшифровывает `m.room.encrypted` и отдаёт plaintext в handler.

**В E2EE-группе:** `@fenik_bot /команда` (упоминание). Store с ключами должен сохраняться между рестартами.

## 5. Запуск бота (Feniks)

```bash
SETKA_BOT_KEY=localpart:MAS_PASSWORD:setka_…
# SETKA_BOT_MATRIX_SYNC=1  # mod-команды; для E2EE intake нужен relay, не sync
```

## 6. Проверка

```bash
# Логин MAS
curl -sS -X POST 'https://matrix.setka-matrix.ru/_matrix/client/v3/login' \
  -H 'Content-Type: application/json' \
  -d '{"type":"m.login.password","identifier":{"type":"m.id.user","user":"fenik_bot"},"password":"…"}'

# Очередь бота
curl -sS "https://matrix.setka-matrix.ru/_matrix/client/v3/setka/bot/api/${TOKEN}/getMe"

# Synapse relay (после сообщения из Web/Android в E2EE)
sudo journalctl -u matrix-synapse --since "1 min ago" | grep "queued client message"
```

## 7. Типичные ошибки

| Симптом | Причина | Решение |
|---------|---------|---------|
| `M_FORBIDDEN` login | Нет пользователя в MAS | `provision-bot.sh` |
| `/newkey` Internal error | Нет MAS credentials | Агент или `SETKA_MAS_*` |
| Бот молчит в E2EE группе | Нет libolm / matrix-nio | `apt install libolm3`, `pip install matrix-nio[e2e]` |
| `bad interpreter ^M` | CRLF с Windows | `sed -i 's/\r$//' script.sh` |
