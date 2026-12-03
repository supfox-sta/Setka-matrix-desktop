"""Setka bot credentials — single ``login:password:setka_key`` string."""

from __future__ import annotations

import os
from dataclasses import dataclass

SETKA_HOMESERVER = "https://matrix.setka-matrix.ru"


@dataclass(frozen=True)
class SetkaBotCredentials:
    """Parsed bot key: ``localpart:password:setka_…``."""

    matrix_user: str
    matrix_password: str
    api_token: str

    @property
    def bot_key(self) -> str:
        return format_bot_key(self.matrix_user, self.matrix_password, self.api_token)

    @property
    def homeserver(self) -> str:
        return SETKA_HOMESERVER


def format_bot_key(matrix_user: str, matrix_password: str, api_token: str) -> str:
    user = matrix_user.lstrip("@").split(":")[0]
    return f"{user}:{matrix_password}:{api_token}"


def parse_bot_key(raw: str) -> SetkaBotCredentials:
    """
    Parse ``login:password:setka_key``.

    Password may contain ``:`` only if split from the right — token always starts with ``setka_``.
    """
    text = raw.strip()
    if not text:
        raise ValueError("empty bot key")
    if text.count(":") < 2:
        raise ValueError("bot key must be login:password:setka_…")

    token_idx = text.rfind(":setka_")
    if token_idx < 0:
        raise ValueError("bot key must end with :setka_… API token")

    api_token = text[token_idx + 1 :]
    rest = text[:token_idx]
    user, password = rest.split(":", 1)
    user = user.lstrip("@").split(":")[0]
    if not user or not password or not api_token.startswith("setka_"):
        raise ValueError("invalid bot key format")
    return SetkaBotCredentials(matrix_user=user, matrix_password=password, api_token=api_token)


def load_bot_key_from_env() -> SetkaBotCredentials:
    raw = os.environ.get("SETKA_BOT_KEY", "").strip()
    if not raw:
        raise ValueError("SETKA_BOT_KEY is not set (format: login:password:setka_…)")
    return parse_bot_key(raw)
