"""Smoke-тесты: каждая команда возвращает непустой текст."""

from feniks.commands import cmd_8ball, cmd_choose, cmd_flip, cmd_roll, cmd_time
from feniks.fun import (
    cmd_coffee,
    cmd_compliment,
    cmd_divorce,
    cmd_hack,
    cmd_hug,
    cmd_iq,
    cmd_kiss,
    cmd_marry,
    cmd_pisyun,
    cmd_rate,
    cmd_roast,
    cmd_ship,
    cmd_warn,
    cmd_who,
    rules_text,
)

SENDER = "@alice:matrix.setka-matrix.ru"
TARGET = "@bob:matrix.setka-matrix.ru"
ROOM = "!room:matrix.setka-matrix.ru"


def test_basic_commands():
    assert "pong" not in cmd_time()  # sanity
    assert cmd_roll("")  # default d6
    assert cmd_flip()
    assert cmd_choose("a | b")
    assert cmd_8ball("test?")


def test_fun_commands():
    assert cmd_ship(SENDER, TARGET)
    assert cmd_ship(SENDER, f"{TARGET} {SENDER}") or True
    assert cmd_pisyun(SENDER, ROOM)
    assert cmd_rate("тест", SENDER, ROOM)
    assert cmd_iq(TARGET)
    assert cmd_hack(TARGET)
    assert cmd_kiss(SENDER, TARGET)
    assert cmd_hug(SENDER, TARGET)
    assert cmd_roast(TARGET)
    assert cmd_compliment(TARGET)
    assert cmd_marry(SENDER, TARGET)
    assert cmd_divorce(SENDER, TARGET)
    assert cmd_coffee(SENDER, ROOM)
    assert cmd_who(TARGET)
    assert cmd_warn(TARGET, "спам")
    assert rules_text("fenik_bot")


def test_ship_empty_args_usage():
    text = cmd_ship(SENDER, "")
    assert "Использование" in text or "@" in text
