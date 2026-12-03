"""SDK helpers with fallback when server copy of setka_bot is outdated."""

from __future__ import annotations

import re
from typing import Any

_BOM = "\ufeff"
_MXID_RE = re.compile(r"@[a-z0-9._=\-/]+:[a-z0-9.\-]+", re.IGNORECASE)


def strip_bom(text: str) -> str:
    return text.replace(_BOM, "").strip()


def event_content_dict(message: dict[str, Any]) -> dict[str, Any]:
    try:
        from setka_bot.text import event_content_dict as _sdk

        return _sdk(message)
    except ImportError:
        pass
    content = message.get("content")
    if not isinstance(content, dict):
        return {}
    inner = content.get("content")
    if isinstance(inner, dict):
        return inner
    return content


def _strip_bom(text: str) -> str:
    return strip_bom(text)


def _strip_mention_colon_prefix(text: str) -> str:
    return re.sub(r"^\s*:\s*", "", text).strip()


def _event_content_dict(message: dict[str, Any]) -> dict[str, Any]:
    content = message.get("content")
    if not isinstance(content, dict):
        return {}
    inner = content.get("content")
    if isinstance(inner, dict):
        return inner
    return content


def _mentions_user_ids(content: dict[str, Any]) -> list[str]:
    mentions = content.get("m.mentions")
    if not isinstance(mentions, dict):
        return []
    return [str(uid) for uid in (mentions.get("user_ids") or []) if uid]


def text_mentions_bot(text: str, bot_mxid: str) -> bool:
    try:
        from setka_bot.text import text_mentions_bot as _sdk

        return _sdk(text, bot_mxid)
    except ImportError:
        pass
    raw = _strip_bom(text)
    if not raw:
        return False
    lower = raw.lower()
    localpart = bot_mxid.lstrip("@").split(":")[0].lower()
    domain = bot_mxid.split(":", 1)[1].lower() if ":" in bot_mxid else ""
    if not localpart:
        return False
    if f"@{localpart}" in lower:
        return True
    if bot_mxid.lower() in lower:
        return True
    if domain and f"@{localpart}:{domain}" in lower:
        return True
    if domain and f"@{localpart}:{domain}:" in lower:
        return True
    if re.match(rf"^{re.escape(localpart)}\s*:?\s*\S", raw, flags=re.IGNORECASE):
        return True
    if re.match(rf"^{re.escape(localpart)}\s*:?\s*$", raw, flags=re.IGNORECASE):
        return True
    return False


def message_mentions_bot(message: dict[str, Any], bot_mxid: str) -> bool:
    try:
        from setka_bot.text import message_mentions_bot as _sdk

        return _sdk(message, bot_mxid)
    except ImportError:
        pass
    raw = str(message.get("text") or message.get("body") or "")
    if text_mentions_bot(raw, bot_mxid):
        return True
    raw_original = str(message.get("raw_text") or "")
    if raw_original and text_mentions_bot(raw_original, bot_mxid):
        return True
    content = _event_content_dict(message)
    if bot_mxid in _mentions_user_ids(content):
        return True
    formatted = str(content.get("formatted_body") or "")
    if formatted and bot_mxid.lower() in formatted.lower():
        return True
    return False


def strip_bot_mention(text: str, bot_mxid: str) -> str:
    try:
        from setka_bot.text import strip_bot_mention as _sdk

        return _sdk(text, bot_mxid)
    except ImportError:
        pass
    rest = _strip_bom(text)
    localpart = bot_mxid.lstrip("@").split(":")[0]
    domain = bot_mxid.split(":", 1)[1] if ":" in bot_mxid else ""
    if localpart:
        if domain:
            rest = re.sub(
                rf"@{re.escape(localpart)}:{re.escape(domain)}\s*:?",
                "",
                rest,
                count=1,
                flags=re.IGNORECASE,
            )
        rest = re.sub(rf"@{re.escape(localpart)}\s*:?", "", rest, count=1, flags=re.IGNORECASE)
        rest = re.sub(
            rf"^{re.escape(localpart)}\s*:?\s*",
            "",
            rest,
            count=1,
            flags=re.IGNORECASE,
        )
    rest = _MXID_RE.sub("", rest)
    rest = _strip_mention_colon_prefix(rest)
    return _strip_bom(rest)


def normalize_group_command(text: str) -> str:
    try:
        from setka_bot.text import normalize_group_command as _sdk

        return _sdk(text)
    except ImportError:
        pass
    rest = _strip_mention_colon_prefix(text.strip())
    if not rest or rest.startswith("/"):
        return rest
    return f"/{rest}"


def parse_bot_command(text: str, *, group: bool = False) -> tuple[str, str]:
    try:
        from setka_bot.text import parse_bot_command as _sdk

        return _sdk(text, group=group)
    except ImportError:
        pass
    text = _strip_bom(text).strip()
    if group:
        text = normalize_group_command(text)
    if not text.startswith("/"):
        return "", text
    parts = text.split(maxsplit=1)
    cmd = parts[0].lower().split("@")[0]
    args = parts[1].strip() if len(parts) > 1 else ""
    return cmd, args


def extract_command_source(message: dict[str, Any], bot_mxid: str, *, group: bool) -> str:
    """
    Element Web pill puts display name in ``body``, not MXID.

    Examples: ``fenik_bot: /ping``, ``Fenik | Чат: /help``.
    """
    body = str(message.get("text") or message.get("body") or "").strip()
    if not body:
        body = str(message.get("raw_text") or "").strip()
    if not body:
        return ""
    if not group:
        return body
    if not message_mentions_bot(message, bot_mxid):
        return body
    if ": " in body:
        _head, tail = body.split(": ", 1)
        if tail.strip():
            return tail.strip()
    slash = body.find("/")
    if slash > 0:
        return body[slash:].strip()
    return body


def prepare_incoming_text(raw: str, bot_mxid: str, *, group: bool) -> str:
    try:
        from setka_bot.text import prepare_incoming_text as _sdk

        return _sdk(raw, bot_mxid, group=group)
    except ImportError:
        pass
    text = strip_bot_mention(raw, bot_mxid)
    if group:
        text = normalize_group_command(text)
    return text.strip()
