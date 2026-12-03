"""Normalize Matrix message text for Setka bots (mentions, BOM, group commands)."""

from __future__ import annotations

import re

_BOM = "\ufeff"
_MXID_RE = re.compile(r"@[a-z0-9._=\-/]+:[a-z0-9.\-]+", re.IGNORECASE)


def strip_bom(text: str) -> str:
    return text.replace(_BOM, "").strip()


def _strip_mention_colon_prefix(text: str) -> str:
    """Element pill: ``@bot:server: ping`` → ``ping``."""
    return re.sub(r"^\s*:\s*", "", text).strip()


def strip_bot_mention(text: str, bot_mxid: str) -> str:
    """Remove ``@bot`` / ``@bot:server`` / ``@bot:server:`` pill MXID from message text."""
    rest = strip_bom(text)
    localpart = bot_mxid.lstrip("@").split(":")[0]
    domain = bot_mxid.split(":", 1)[1] if ":" in bot_mxid else ""
    if localpart:
        if domain:
            # Full MXID with optional trailing colon (Element Web pill).
            rest = re.sub(
                rf"@{re.escape(localpart)}:{re.escape(domain)}\s*:?",
                "",
                rest,
                count=1,
                flags=re.IGNORECASE,
            )
        rest = re.sub(rf"@{re.escape(localpart)}\s*:?", "", rest, count=1, flags=re.IGNORECASE)
    rest = _MXID_RE.sub("", rest)
    rest = _strip_mention_colon_prefix(rest)
    if localpart:
        rest = re.sub(
            rf"^{re.escape(localpart)}\s*:?\s*",
            "",
            rest,
            count=1,
            flags=re.IGNORECASE,
        )
    return strip_bom(rest)


def event_content_dict(message: dict) -> dict:
    """Matrix event ``content`` (handles nio ``source`` wrapper)."""
    content = message.get("content")
    if not isinstance(content, dict):
        return {}
    inner = content.get("content")
    if isinstance(inner, dict):
        return inner
    return content


def _mentions_user_ids(content: dict) -> list[str]:
    mentions = content.get("m.mentions")
    if not isinstance(mentions, dict):
        return []
    user_ids = mentions.get("user_ids") or []
    return [str(uid) for uid in user_ids if uid]


def text_mentions_bot(text: str, bot_mxid: str) -> bool:
    """
    Match manual @mentions and Element pill bodies.

    Element Web pill ``body`` is display name, e.g. ``fenik_bot: /ping`` (no ``@``).
    """
    raw = strip_bom(text)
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
    # Element pill: "fenik_bot: /cmd" or "fenik_bot /cmd"
    if re.match(rf"^{re.escape(localpart)}\s*:?\s*\S", raw, flags=re.IGNORECASE):
        return True
    if re.match(rf"^{re.escape(localpart)}\s*:?\s*$", raw, flags=re.IGNORECASE):
        return True
    return False


def message_mentions_bot(message: dict, bot_mxid: str) -> bool:
    """Text @mention, Element pill body, ``m.mentions``, or Synapse ``raw_text``."""
    raw = str(message.get("text") or message.get("body") or "")
    if text_mentions_bot(raw, bot_mxid):
        return True
    raw_original = str(message.get("raw_text") or "")
    if raw_original and text_mentions_bot(raw_original, bot_mxid):
        return True
    content = event_content_dict(message)
    if bot_mxid in _mentions_user_ids(content):
        return True
    formatted = str(content.get("formatted_body") or "")
    if formatted and bot_mxid.lower() in formatted.lower():
        return True
    return False


def normalize_group_command(text: str) -> str:
    """
    In groups allow ``@fenik_bot ping`` without leading ``/``.

    After mention strip: ``ping`` → ``/ping``; ``:/ping`` → ``/ping``.
    """
    rest = _strip_mention_colon_prefix(text.strip())
    if not rest:
        return rest
    if rest.startswith("/"):
        return rest
    return f"/{rest}"


def parse_bot_command(text: str, *, group: bool = False) -> tuple[str, str]:
    text = strip_bom(text).strip()
    if group:
        text = normalize_group_command(text)
    if not text.startswith("/"):
        return "", text
    parts = text.split(maxsplit=1)
    cmd = parts[0].lower().split("@")[0]
    args = parts[1].strip() if len(parts) > 1 else ""
    return cmd, args


def extract_command_source(message: dict, bot_mxid: str, *, group: bool) -> str:
    """Element pill body → command text (see ``message_mentions_bot``)."""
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
    text = strip_bot_mention(raw, bot_mxid)
    if group:
        text = normalize_group_command(text)
    return text.strip()
