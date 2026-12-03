#!/bin/sh
# Create or update a Setka bot user in MAS (run on the MAS server).
#
# Usage:
#   ./provision-bot.sh feniks 'MyPassword14!!' 'Feniks | Чат Менеджер'
#   ./provision-bot.sh bottool_bot 'secret' 'BotCreator'
#
# Env (optional):
#   MAS_CLI=/opt/mas/mas-cli
#   MAS_CONFIG=/opt/mas/config.yaml

set -euo pipefail

MAS_CLI="${MAS_CLI:-/opt/mas/mas-cli}"
MAS_CONFIG="${MAS_CONFIG:-/opt/mas/config.yaml}"

if [ $# -lt 2 ]; then
  echo "Usage: $0 <username|localpart> <password> [display_name]" >&2
  exit 1
fi

RAW_USER="$1"
PASSWORD="$2"
DISPLAY="${3:-$1}"

# feniks → feniks_bot
LOCALPART="${RAW_USER#@}"
LOCALPART="${LOCALPART%%:*}"
LOCALPART="${LOCALPART%_bot}_bot"

run_mas() {
  "$MAS_CLI" --config "$MAS_CONFIG" "$@"
}

REG_ERR="$(mktemp)"
if run_mas manage register-user --yes "$LOCALPART" \
  --password "$PASSWORD" \
  --ignore-password-complexity \
  --display-name "$DISPLAY" 2>"$REG_ERR"; then
  rm -f "$REG_ERR"
  echo "ok: created $LOCALPART"
  exit 0
fi

REG_OUT="$(cat "$REG_ERR")"
rm -f "$REG_ERR"

if printf '%s' "$REG_OUT" | grep -qiE 'already exists|already registered|conflict|in use'; then
  run_mas manage set-password "$LOCALPART" "$PASSWORD" --ignore-complexity
  echo "ok: password updated for $LOCALPART"
  exit 0
fi

printf '%s\n' "$REG_OUT" >&2
exit 1
