"""Проверка парсинга команд Feniks."""

from feniks.parse import COMMAND_ALIASES, parse_incoming_message

BOT = "@fenik_bot:matrix.setka-matrix.ru"


def _msg(text: str, **extra) -> dict:
    return {"text": text, "chat_id": "!room:matrix.setka-matrix.ru", **extra}


def test_group_slash_ping():
    out = parse_incoming_message(_msg("/ping"), bot_mxid=BOT, is_dm=False)
    assert out == ("/ping", "/ping", "")


def test_group_bare_ping_ignored():
    assert parse_incoming_message(_msg("ping"), bot_mxid=BOT, is_dm=False) is None


def test_group_pill_ship():
    out = parse_incoming_message(
        _msg("fenik_bot: /ship"),
        bot_mxid=BOT,
        is_dm=False,
    )
    assert out is not None
    assert out[1] == "/ship"


def test_group_slug_alias():
    out = parse_incoming_message(_msg("/slug"), bot_mxid=BOT, is_dm=False)
    assert out is not None
    assert out[1] == "/ship"


def test_dm_plain_text():
    out = parse_incoming_message(_msg("привет"), bot_mxid=BOT, is_dm=True)
    assert out == ("привет", "", "привет")


def test_all_fun_commands_parse():
    for cmd in (
        "/ship",
        "/slug",
        "/pisyun",
        "/rate",
        "/iq",
        "/hack",
        "/kiss",
        "/hug",
        "/roast",
        "/compliment",
        "/marry",
        "/divorce",
        "/coffee",
        "/who",
        "/roll",
        "/flip",
        "/choose",
        "/8ball",
        "/ball",
        "/ping",
        "/id",
        "/time",
        "/help",
        "/helpfun",
        "/helpmod",
        "/start",
    ):
        out = parse_incoming_message(_msg(cmd), bot_mxid=BOT, is_dm=False)
        assert out is not None, cmd
        assert out[1], cmd


def test_mod_commands_parse():
    for cmd in ("/kick", "/ban", "/unban", "/warn", "/admins", "/staff", "/rules"):
        out = parse_incoming_message(_msg(cmd), bot_mxid=BOT, is_dm=False)
        assert out is not None
        assert out[1]


def test_dm_only_commands():
    for cmd in ("/add", "/invite", "/grouphelp"):
        out = parse_incoming_message(_msg(cmd), bot_mxid=BOT, is_dm=True)
        assert out is not None
        assert out[1] == "/add"


def test_aliases_map():
    assert COMMAND_ALIASES["/slug"] == "/ship"
