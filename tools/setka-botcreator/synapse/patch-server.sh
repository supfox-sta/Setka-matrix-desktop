#!/bin/sh
# Add setka_bots to REQUIRED_ON_BACKGROUND_TASK_STARTUP (needed for m.text -> getUpdates).
set -e
SYNAPSE_ROOT="$(python3 -c 'import synapse, pathlib; print(pathlib.Path(synapse.__file__).parent)')"
SERVER_PY="$SYNAPSE_ROOT/server.py"
if grep -q '"setka_bots"' "$SERVER_PY" || grep -q "'setka_bots'" "$SERVER_PY"; then
    echo "OK: setka_bots already in $SERVER_PY"
    exit 0
fi
if ! grep -q 'REQUIRED_ON_BACKGROUND_TASK_STARTUP' "$SERVER_PY"; then
    echo "ERROR: REQUIRED_ON_BACKGROUND_TASK_STARTUP not found in $SERVER_PY"
    exit 1
fi
python3 - "$SERVER_PY" <<'PY'
import sys
path = sys.argv[1]
text = open(path, encoding="utf-8").read()
needle = "REQUIRED_ON_BACKGROUND_TASK_STARTUP"
idx = text.find(needle)
if idx < 0:
    raise SystemExit("list not found")
start = text.find("[", idx)
end = text.find("]", start)
if start < 0 or end < 0:
    raise SystemExit("could not find list brackets")
block = text[start : end + 1]
if "setka_bots" in block:
    print("already patched")
    sys.exit(0)
# insert after setka_sydent if present, else before closing ]
if '"setka_sydent"' in block or "'setka_sydent'" in block:
    block = block.replace(
        '"setka_sydent",',
        '"setka_sydent",\n    "setka_bots",',
        1,
    )
    block = block.replace(
        "'setka_sydent',",
        "'setka_sydent',\n    'setka_bots',",
        1,
    )
else:
    block = block[:-1] + '\n    "setka_bots",\n]'
new_text = text[:start] + block + text[end + 1 :]
open(path, "w", encoding="utf-8").write(new_text)
print("Patched:", path)
PY
echo "Restart Synapse: sudo systemctl restart matrix-synapse"
