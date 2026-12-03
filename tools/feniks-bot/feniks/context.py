"""Контекст входящего сообщения."""

from __future__ import annotations

from dataclasses import dataclass

from setka_bot.credentials import SetkaBotCredentials


@dataclass(frozen=True)
class MessageContext:
    chat_id: str
    message_id: str
    sender: str
    text: str
    cmd: str
    args: str
    is_dm: bool
    reply_to_event_id: str | None = None

    @property
    def is_group(self) -> bool:
        return not self.is_dm


def homeserver_domain(homeserver: str) -> str:
    return homeserver.removeprefix("https://").removeprefix("http://").rstrip("/")


def bot_mxid(creds: SetkaBotCredentials) -> str:
    return f"@{creds.matrix_user}:{homeserver_domain(creds.homeserver)}"


def text_mentions_bot(text: str, bot_mxid: str) -> bool:
    from setka_bot.text import text_mentions_bot as _sdk_mentions

    return _sdk_mentions(text, bot_mxid)
