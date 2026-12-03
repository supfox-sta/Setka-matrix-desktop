# Setka BotCreator

Service and SDK for bots on **matrix.setka-matrix.ru**.  
© S/Group. All rights reserved.

Users manage bots in a DM with `@bottool_bot:matrix.setka-matrix.ru` (Setka Web: Settings → BotCreator → Open chat).

- **API reference:** [API.md](./API.md)
- **Python SDK:** [sdk/README.md](./sdk/README.md)
- **Server patches:** [synapse/README.md](./synapse/README.md)

## Deploy

1. Install Synapse patches and set `SETKA_BOTCREATOR_SERVICE_TOKEN`.
2. Create the `bottool` bot once (admin / MAS) and save its `setka_…` token.
3. Configure `/etc/setka-botcreator.env` (see `debian/setka-botcreator.env`).
4. Run `setka-botcreator` systemd service.

```bash
pip install -r requirements.txt
export SETKA_HOMESERVER=https://matrix.setka-matrix.ru
export SETKA_BOTCREATOR_TOKEN=setka_…
export SETKA_BOTCREATOR_SERVICE_TOKEN=…
export SETKA_BOTCREATOR_MATRIX_USER=bottool_bot
export SETKA_BOTCREATOR_MATRIX_PASSWORD=…   # MAS password, not access token
python botcreator.py
```

### Env (three values)

| Variable | What |
|----------|------|
| `SETKA_BOTCREATOR_TOKEN` | Setka API key (`setka_…`) |
| `SETKA_BOTCREATOR_MATRIX_USER` | MAS login (localpart) |
| `SETKA_BOTCREATOR_MATRIX_PASSWORD` | MAS password |

Auth server: **auth.setka-matrix.ru**. Access tokens live ~5 min; the service refreshes them via `refresh_token` from `m.login.password`.

Set password via `debian/set-matrix-password.sh` or `/newkey bottool` in chat.

## BotCreator commands

| Command | Description |
|---------|-------------|
| `/start`, `/help` | Help and quick buttons |
| `/newbot` | Create bot (wizard) |
| `/mybots` | List bots |
| `/token`, `/newkey` | Regenerate API token or Matrix key |
| `/setname`, `/setavatar` | Edit bot profile |
| `/deletebot` | Remove bot |
| `/setwebhook`, `/setcommands` | Webhook and slash menu |
| `/api` | Short API reference |
| `/cancel` | Cancel wizard |
