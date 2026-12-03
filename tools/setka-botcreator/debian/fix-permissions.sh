#!/bin/sh
# Fix ownership after install as root (venv, state, code). Run: sudo ./fix-permissions.sh
id setka-botcreator >/dev/null 2>&1 || useradd --system --home /opt/setka-botcreator --shell /usr/sbin/nologin setka-botcreator
mkdir -p /opt/setka-botcreator /var/lib/setka-botcreator
chown -R setka-botcreator:setka-botcreator /opt/setka-botcreator /var/lib/setka-botcreator
chmod 750 /var/lib/setka-botcreator
echo "OK: /opt/setka-botcreator and /var/lib/setka-botcreator owned by setka-botcreator"
