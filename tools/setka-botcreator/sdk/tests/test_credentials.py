from setka_bot.credentials import format_bot_key, parse_bot_key

SETKA_HOMESERVER = "https://matrix.setka-matrix.ru"


def test_parse_bot_key_simple():
    creds = parse_bot_key("mybot_bot:secret:setka_abc123")
    assert creds.matrix_user == "mybot_bot"
    assert creds.matrix_password == "secret"
    assert creds.api_token == "setka_abc123"
    assert creds.homeserver == SETKA_HOMESERVER


def test_parse_bot_key_password_with_colons():
    creds = parse_bot_key("mybot_bot:pass:word:part:setka_token")
    assert creds.matrix_password == "pass:word:part"
    assert creds.api_token == "setka_token"


def test_format_bot_key_roundtrip():
    raw = "mybot_bot:secret:setka_abc"
    creds = parse_bot_key(raw)
    assert creds.bot_key == raw
    assert format_bot_key(creds.matrix_user, creds.matrix_password, creds.api_token) == raw
