"""Разбор цели модерации: MXID, @localpart, matrix.to, ответ на сообщение."""

from __future__ import annotations

import re
from typing import Any

from feniks.compat import event_content_dict
from feniks.matrix_room import fetch_event_sender

MXID_RE = re.compile(r"@[a-z0-9._=\-/]+:[a-z0-9.\-]+", re.IGNORECASE)
MATRIX_TO_RE = re.compile(
    r"matrix\.to/#/(?P<mxid>@[^)\s\]]+)",
    re.IGNORECASE,
)
LOCAL_AT_RE = re.compile(
    r"@([a-z0-9._=\-/]+)(?::([a-z0-9.\-]+))?(?=\s|$|[)\],])",
    re.IGNORECASE,
)


def homeserver_domain(homeserver: str) -> str:
    return homeserver.removeprefix("https://").removeprefix("http://").rstrip("/")


def normalize_mxid(raw: str, default_domain: str) -> str | None:
    text = raw.strip()
    if not text:
        return None
    if not text.startswith("@"):
        text = f"@{text}"
    if ":" not in text:
        return f"{text}:{default_domain}"
    local, domain = text.split(":", 1)
    local = local.lstrip("@")
    domain = domain.strip() or default_domain
    # Частая опечатка: @user:setka-matrix.ru → полный домен homeserver.
    if domain in ("setka-matrix.ru", "matrix.setka-matrix.ru") or "." not in domain:
        domain = default_domain
    return f"@{local}:{domain}"


def reply_to_event_id(message: dict[str, Any]) -> str | None:
    content = event_content_dict(message)
    relates = content.get("m.relates_to")
    if not isinstance(relates, dict):
        return None
    in_reply = relates.get("m.in_reply_to")
    if isinstance(in_reply, dict):
        event_id = str(in_reply.get("event_id") or "").strip()
        if event_id:
            return event_id
    return None


def extract_target_mxid(args: str, *, default_domain: str) -> tuple[str | None, str]:
    text = args.strip()
    if not text:
        return None, ""

    for match in MATRIX_TO_RE.finditer(text):
        mxid = normalize_mxid(match.group("mxid"), default_domain)
        if mxid:
            rest = text[match.end() :].strip()
            return mxid, rest

    match = MXID_RE.search(text)
    if match:
        return match.group(0), text[match.end() :].strip()

    local_match = LOCAL_AT_RE.search(text)
    if local_match:
        raw = f"@{local_match.group(1)}"
        if local_match.group(2):
            raw += f":{local_match.group(2)}"
        mxid = normalize_mxid(raw, default_domain)
        if mxid:
            return mxid, text[local_match.end() :].strip()

    return None, text


def extract_all_mxids(args: str, *, default_domain: str) -> list[str]:
    found: list[str] = []
    for match in MATRIX_TO_RE.finditer(args):
        mxid = normalize_mxid(match.group("mxid"), default_domain)
        if mxid and mxid not in found:
            found.append(mxid)
    for match in MXID_RE.finditer(args):
        mxid = match.group(0)
        if mxid not in found:
            found.append(mxid)
    for match in LOCAL_AT_RE.finditer(args):
        raw = f"@{match.group(1)}"
        if match.group(2):
            raw += f":{match.group(2)}"
        mxid = normalize_mxid(raw, default_domain)
        if mxid and mxid not in found:
            found.append(mxid)
    return found


async def resolve_mod_target(
    message: dict[str, Any],
    args: str,
    *,
    auth: Any,
    homeserver: str,
    session: Any,
    default_domain: str,
) -> tuple[str | None, str]:
    """
    Цель для /warn /kick /ban /mute:

    1. MXID / @localpart / matrix.to в аргументах
    2. Ответ на сообщение → автор того сообщения
    """
    target, reason = extract_target_mxid(args, default_domain=default_domain)
    if target:
        return target, reason

    reply_id = reply_to_event_id(message)
    if not reply_id:
        return None, args.strip()

    room_id = str(message.get("chat_id") or "")
    sender = await fetch_event_sender(
        auth,
        homeserver,
        room_id,
        reply_id,
        session,
    )
    if sender:
        return sender, args.strip()
    return None, args.strip()
