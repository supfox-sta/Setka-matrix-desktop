#!/bin/bash
# Update setka_bot on Debian and reinstall into Feniks / BotCreator venvs.
# Run on server after copying sdk/setka_bot/*.py from dev machine.
set -euo pipefail

SDK="/opt/setka-botcreator/sdk"
FENIKS_VENV="/opt/feniks-bot/venv"
BOTCREATOR_VENV="/opt/setka-botcreator/venv"

if ! grep -q 'def message_mentions_bot' "$SDK/setka_bot/text.py" 2>/dev/null; then
  echo "ERROR: $SDK/setka_bot/text.py is outdated (no message_mentions_bot)."
  echo "Copy from dev machine first, e.g.:"
  echo "  scp -r sdk/setka_bot/* root@debian:/opt/setka-botcreator/sdk/setka_bot/"
  exit 1
fi

if [[ -x "$FENIKS_VENV/bin/pip" ]]; then
  "$FENIKS_VENV/bin/pip" install -e "$SDK"
  echo "OK: SDK installed into Feniks venv"
fi

if [[ -x "$BOTCREATOR_VENV/bin/pip" ]]; then
  "$BOTCREATOR_VENV/bin/pip" install -e "$SDK"
  echo "OK: SDK installed into BotCreator venv"
fi

"$FENIKS_VENV/bin/python" -c "from setka_bot.text import message_mentions_bot; print('import OK')"
systemctl restart feniks-bot setka-botcreator 2>/dev/null || systemctl restart feniks-bot
echo "Done."
