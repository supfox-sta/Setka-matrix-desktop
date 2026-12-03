#!/bin/sh
# MAS password for BotCreator service bot (m.login.password — not access token).
# Usage: sudo sh set-matrix-password.sh [/etc/setka-botcreator.env]

set -e

ENV_FILE="${1:-/etc/setka-botcreator.env}"

if [ ! -f "$ENV_FILE" ]; then
  echo "ERROR: env file not found: $ENV_FILE"
  exit 1
fi

_strip_cr() {
  printf '%s' "$1" | tr -d '\r'
}

BOT_TOKEN="$(_strip_cr "$(grep '^SETKA_BOTCREATOR_TOKEN=' "$ENV_FILE" | cut -d= -f2-)")"
SERVICE_TOKEN="$(_strip_cr "$(grep '^SETKA_BOTCREATOR_SERVICE_TOKEN=' "$ENV_FILE" | cut -d= -f2-)")"
HOMESERVER="$(_strip_cr "$(grep '^SETKA_HOMESERVER=' "$ENV_FILE" | cut -d= -f2-)")"
MATRIX_USER="$(_strip_cr "$(grep '^SETKA_BOTCREATOR_MATRIX_USER=' "$ENV_FILE" | cut -d= -f2-)")"
MATRIX_USER="${MATRIX_USER:-bottool_bot}"

if [ -z "$BOT_TOKEN" ] || [ -z "$SERVICE_TOKEN" ]; then
  echo "ERROR: SETKA_BOTCREATOR_TOKEN / SERVICE_TOKEN not found in $ENV_FILE"
  exit 1
fi

SERVER_NAME="${HOMESERVER#https://}"
SERVER_NAME="${SERVER_NAME#http://}"
SERVER_NAME="${SERVER_NAME%%/*}"

RESP="$(curl -sS -X POST "${HOMESERVER}/_matrix/client/v3/setka/botcreator/dispatch" \
  -H "Authorization: Bearer ${SERVICE_TOKEN}" \
  -H "Content-Type: application/json" \
  -d "{\"owner_user_id\":\"@${MATRIX_USER}:${SERVER_NAME}\",\"action\":\"reset_matrix_password\",\"params\":{\"bot_token\":\"${BOT_TOKEN}\"}}")"

echo "$RESP" | python3 -m json.tool 2>/dev/null || echo "$RESP"

MATRIX_USER="$(_strip_cr "$(echo "$RESP" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('matrix_user',''))" 2>/dev/null || true)")"
MATRIX_PASSWORD="$(_strip_cr "$(echo "$RESP" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('matrix_password',''))" 2>/dev/null || true)")"

if [ -n "$MATRIX_PASSWORD" ]; then
  echo ""
  echo "Add to $ENV_FILE (MAS login + password, not access token):"
  echo "SETKA_BOTCREATOR_MATRIX_USER=${MATRIX_USER}"
  echo "SETKA_BOTCREATOR_MATRIX_PASSWORD=${MATRIX_PASSWORD}"
  echo ""
  echo "Then: sudo systemctl restart setka-botcreator"
  exit 0
fi

echo ""
echo "ERROR: reset_matrix_password failed."
echo ""
echo "With MAS (auth.setka-matrix.ru) Synapse needs MAS admin credentials."
echo "Add to matrix-synapse environment and restart Synapse:"
echo "  SETKA_MAS_URL=https://auth.setka-matrix.ru"
echo "  SETKA_MAS_ADMIN_TOKEN=<PAT with urn:mas:admin>"
echo "  # or SETKA_MAS_CLIENT_ID + SETKA_MAS_CLIENT_SECRET"
echo ""
echo "Or set password manually:"
echo "  mas-cli manage set-password ${MATRIX_USER} '<password>' --ignore-complexity"
echo "Then put login/password in $ENV_FILE and restart setka-botcreator."
exit 1
