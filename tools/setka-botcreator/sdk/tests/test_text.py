from setka_bot.text import (
    message_mentions_bot,
    normalize_group_command,
    parse_bot_command,
    prepare_incoming_text,
    text_mentions_bot,
)

BOT = "@fenik_bot:matrix.setka-matrix.ru"


def test_text_mentions_bot_pill():
    assert text_mentions_bot("fenik_bot: /ping", BOT)


def test_prepare_incoming_group_ping():
    text = prepare_incoming_text("ping", BOT, group=True)
    cmd, _ = parse_bot_command(text, group=True)
    assert cmd == "/ping"


def test_prepare_incoming_strip_mention():
    text = prepare_incoming_text("@fenik_bot:matrix.setka-matrix.ru /ping", BOT, group=True)
    cmd, _ = parse_bot_command(text, group=True)
    assert cmd == "/ping"


def test_message_mentions_m_mentions():
    msg = {
        "text": "hello",
        "content": {"m.mentions": {"user_ids": [BOT]}},
    }
    assert message_mentions_bot(msg, BOT)


def test_normalize_group_command():
    assert normalize_group_command("ping") == "/ping"
