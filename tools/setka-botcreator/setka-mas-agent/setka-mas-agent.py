#!/usr/bin/env python3
"""
Tiny HTTP agent on the MAS host — runs mas-cli for Synapse BotCreator.

Compatible with Python 3.6+ (RHEL/CentOS 7 default python3).

Listen on LAN only (default 127.0.0.1:8765). Synapse calls:
  POST /provision   {"localpart":"feniks_bot","password":"…","display_name":"Feniks"}
  POST /set-password {"localpart":"feniks_bot","password":"…"}

Auth: Authorization: Bearer <SETKA_MAS_PROVISION_TOKEN>
"""

import json
import os
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn
from typing import Any, Dict

try:
    from http.server import ThreadingHTTPServer  # Python 3.7+
except ImportError:

    class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
        daemon_threads = True


HOST = os.environ.get("SETKA_MAS_AGENT_HOST", "127.0.0.1")
PORT = int(os.environ.get("SETKA_MAS_AGENT_PORT", "8765"))
TOKEN = os.environ.get("SETKA_MAS_AGENT_TOKEN", "").strip()
SCRIPT = os.environ.get(
    "SETKA_MAS_PROVISION_SCRIPT",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "provision-bot.sh"),
)


def _normalize_localpart(raw):
    name = raw.lstrip("@").split(":")[0].lower()
    if name.endswith("_bot"):
        name = name[:-4]
    return "{}_bot".format(name)


def _run_provision(localpart, password, display_name):
    proc = subprocess.run(
        [SCRIPT, localpart, password, display_name],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
        check=False,
    )
    if proc.returncode != 0:
        return {
            "ok": False,
            "error": (proc.stderr or proc.stdout or "provision failed").strip(),
            "returncode": proc.returncode,
        }
    return {
        "ok": True,
        "localpart": _normalize_localpart(localpart),
        "message": (proc.stdout or "ok").strip(),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "SetkaMasAgent/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _unauthorized(self):
        body = json.dumps({"ok": False, "error": "unauthorized"}).encode("utf-8")
        self.send_response(401)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _check_auth(self):
        if not TOKEN:
            return False
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return False
        return auth[7:].strip() == TOKEN

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        data = json.loads(raw.decode("utf-8") or "{}")
        if not isinstance(data, dict):
            raise ValueError("body must be a JSON object")
        return data

    def do_POST(self):  # noqa: N802
        if not self._check_auth():
            self._unauthorized()
            return
        try:
            data = self._read_json()
        except Exception as e:
            self._json(400, {"ok": False, "error": str(e)})
            return

        localpart = str(data.get("localpart") or data.get("username") or "").strip()
        password = str(data.get("password") or "")
        if not localpart or not password:
            self._json(400, {"ok": False, "error": "localpart and password required"})
            return

        localpart = _normalize_localpart(localpart)
        display_name = str(data.get("display_name") or localpart)

        if self.path.rstrip("/") == "/set-password":
            result = _run_provision(localpart, password, display_name)
        elif self.path.rstrip("/") == "/provision":
            result = _run_provision(localpart, password, display_name)
        else:
            self._json(404, {"ok": False, "error": "not found"})
            return

        self._json(200 if result.get("ok") else 502, result)

    def do_GET(self):  # noqa: N802
        if self.path.rstrip("/") == "/health":
            self._json(200, {"ok": True})
            return
        self._json(404, {"ok": False, "error": "not found"})


def _fail(message):
    sys.stderr.write("setka-mas-agent: %s\n" % message)
    sys.exit(1)


def main():
    if sys.version_info < (3, 6):
        _fail("Python 3.6+ required, got %s" % sys.version.split()[0])

    if not TOKEN:
        _fail(
            "SETKA_MAS_AGENT_TOKEN is empty — set it in /etc/setka-mas-agent.env "
            "(not SETKA_MAS_PROVISION_TOKEN; that name is only on Synapse)."
        )
    if not os.path.isfile(SCRIPT):
        _fail("provision script not found: %s" % SCRIPT)
    if not os.access(SCRIPT, os.X_OK):
        _fail("provision script is not executable: %s (run: chmod +x %s)" % (SCRIPT, SCRIPT))

    try:
        httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError as exc:
        _fail(
            "cannot bind http://%s:%s: %s. "
            "If Synapse is on another host, use SETKA_MAS_AGENT_HOST=0.0.0.0 "
            "and restrict port 8765 in the firewall to Synapse only."
            % (HOST, PORT, exc)
        )

    sys.stderr.write("Setka MAS agent listening on http://%s:%s (python %s)\n" % (
        HOST, PORT, sys.version.split()[0],
    ))
    httpd.serve_forever()


if __name__ == "__main__":
    main()
