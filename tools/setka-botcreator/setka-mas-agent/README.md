# MAS provision для Setka BotCreator

На Setka логин идёт через **MAS**. Пользователь должен существовать в MAS — иначе `m.login.password` даёт `M_FORBIDDEN`, а `mas-cli set-password` — `User not found`.

Synapse **не создаёт** MAS-аккаунт через `register_user` — только строку в своей БД.

## Быстрый фикс feniks (вручную на MAS)

```bash
cd /opt/setka-mas-agent
sed -i 's/\r$//' provision-bot.sh setka-mas-agent.py   # если копировали с Windows
chmod +x provision-bot.sh
./provision-bot.sh feniks 'SETKAPASSWORD14!!' 'Feniks | Чат Менеджер'
```

Проверка логина:

```bash
curl -sS -X POST 'https://matrix.setka-matrix.ru/_matrix/client/v3/login' \
  -H 'Content-Type: application/json' \
  -d '{"type":"m.login.password","identifier":{"type":"m.id.user","user":"feniks_bot"},"password":"SETKAPASSWORD14!!"}'
```

Потом в `/etc/feniks-bot.env`:

```
SETKA_BOT_KEY=feniks_bot:SETKAPASSWORD14!!:setka_…
```

`/newkey feniks` в bottool после настройки агента (ниже) сделает то же самое автоматически.

## Агент для Synapse (рекомендуется)

Сервер MAS и Synapse в одной сети — Synapse дергает HTTP на MAS, агент вызывает `mas-cli`.

### 1. На сервере MAS (`192.168.1.50`)

Скопируйте папку `setka-mas-agent/` на MAS-сервер (scp, git, rsync).

```bash
sudo mkdir -p /opt/setka-mas-agent
sudo cp provision-bot.sh setka-mas-agent.py setka-mas-agent.service /opt/setka-mas-agent/
sudo chmod +x /opt/setka-mas-agent/provision-bot.sh
sed -i 's/\r$//' /opt/setka-mas-agent/provision-bot.sh /opt/setka-mas-agent/setka-mas-agent.py

TOKEN="$(openssl rand -hex 32)"
echo "Сохраните TOKEN для Synapse: ${TOKEN}"

sudo tee /etc/setka-mas-agent.env <<EOF
SETKA_MAS_AGENT_TOKEN=${TOKEN}
SETKA_MAS_AGENT_HOST=0.0.0.0
SETKA_MAS_AGENT_PORT=8765
MAS_CLI=/opt/mas/mas-cli
MAS_CONFIG=/opt/mas/config.yaml
SETKA_MAS_PROVISION_SCRIPT=/opt/setka-mas-agent/provision-bot.sh
EOF

sudo cp /opt/setka-mas-agent/setka-mas-agent.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now setka-mas-agent
curl -sS http://192.168.1.50:8765/health
```

`SETKA_MAS_AGENT_HOST=0.0.0.0` — слушать на всех интерфейсах (надёжнее, чем `192.168.1.50`: bind падает, если этот IP не назначен интерфейсу). Порт **8765** откройте только для Synapse (`192.168.1.148`):

```bash
# ufw (если используется):
sudo ufw allow from 192.168.1.148 to any port 8765 proto tcp
```

### Если сервис падает (exit-code 1)

```bash
python3 --version   # нужен 3.6+ (скрипт совместим с RHEL/CentOS 7)
sudo journalctl -u setka-mas-agent -n 20 --no-pager
```

Частые причины:
- **SyntaxError: future feature annotations** — обновите `/opt/setka-mas-agent/setka-mas-agent.py` (старая версия требовала Python 3.7+)
- **пустой токен** — в env должно быть `SETKA_MAS_AGENT_TOKEN=…`, не `SETKA_MAS_PROVISION_TOKEN`
- **нет provision-bot.sh** или не `chmod +x`
- **cannot bind** — смените `SETKA_MAS_AGENT_HOST` на `0.0.0.0`
- **CRLF с Windows** — `sed -i 's/\r$//' /etc/setka-mas-agent.env`

Проверка вручную (с MAS):

```bash
curl -sS -X POST http://127.0.0.1:8765/provision \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"username":"test_bot","password":"TestPass123!!","display_name":"Test"}'
```

### 2. На сервере Synapse / BotTool (`192.168.1.148`)

В environment `matrix-synapse` (например `/etc/default/matrix-synapse` или override systemd):

```bash
SETKA_MAS_PROVISION_URL=http://192.168.1.50:8765
SETKA_MAS_PROVISION_TOKEN=<тот же TOKEN из шага 1>
```

```bash
# Обновить setka_bots.py на Synapse (если ещё не стоит):
SYNAPSE_ROOT="$(python3 -c 'import synapse, pathlib; print(pathlib.Path(synapse.__file__).parent)')"
sudo cp /opt/setka-botcreator/synapse/handlers/setka_bots.py "$SYNAPSE_ROOT/handlers/"
sudo systemctl restart matrix-synapse
```

На том же хосте (`192.168.1.148`) — BotTool и Feniks:

```bash
cd /opt/setka-botcreator/sdk && pip install -e .
sudo systemctl restart setka-botcreator feniks-bot
```

### 3. Проверка

```
/newkey feniks
```

Должен вернуть новый пароль без Internal server error.

`/newbot` для новых ботов тоже пойдёт через MAS → Synapse sync → `setka_bots`.

## Альтернатива: MAS Admin HTTP API

Если есть OAuth client с `urn:mas:admin`, на Synapse достаточно:

```bash
SETKA_MAS_URL=https://auth.setka-matrix.ru
SETKA_MAS_CLIENT_ID=…
SETKA_MAS_CLIENT_SECRET=…
```

Агент не нужен — но нужны service credentials в MAS.
