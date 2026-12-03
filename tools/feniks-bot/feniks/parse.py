"""Разбор входящих сообщений Feniks (тестируемый слой)."""

from __future__ import annotations

from typing import Any

from feniks.compat import (
    extract_command_source,
    parse_bot_command,
    strip_bom,
    strip_bot_mention,
)

# Опечатки и синонимы → каноническая команда.
COMMAND_ALIASES: dict[str, str] = {
    "/slug": "/ship",
    "/shipp": "/ship",
    "/ball": "/8ball",
    "/staff": "/admins",
    "/invite": "/add",
    "/grouphelp": "/add",
}


def bot_hint(mxid: str) -> str:
    return mxid.split(":")[0].lstrip("@")


def normalize_command(cmd: str) -> str:
    key = cmd.lower().split("@")[0]
    return COMMAND_ALIASES.get(key, key)


def parse_incoming_message(
    msg: dict[str, Any],
    *,
    bot_mxid: str,
    is_dm: bool,
) -> tuple[str, str, str] | None:
    """
    Вернуть ``(text, cmd, args)`` или ``None``.

    Группа: только команды со ``/`` (``ping`` без слэша игнорируется).
    ЛС: любой текст; команды — со ``/``.
    """
    raw = strip_bom(str(msg.get("text") or msg.get("body") or "")).strip()
    if not raw:
        return None

    if is_dm:
        text = raw
    else:
        source = extract_command_source(msg, bot_mxid, group=True) or raw
        text = strip_bot_mention(strip_bom(source), bot_mxid).strip()
        if not text.startswith("/"):
            return None

    cmd, args = parse_bot_command(text, group=False)
    cmd = normalize_command(cmd)
    return text, cmd, args
