"""Справка, клавиатуры, парсинг команд."""

from __future__ import annotations

import random
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from feniks import __version__

BOT_NAME = "Feniks"
def bot_username_hint(bot_mxid: str) -> str:
    return bot_mxid.split(":")[0].lstrip("@")

MSK = ZoneInfo("Europe/Moscow")

EIGHT_BALL = (
    "Бесспорно",
    "Да",
    "Без сомнения",
    "Можешь быть уверен",
    "Скорее да",
    "Спроси позже",
    "Лучше не говорить",
    "Сейчас нельзя предсказать",
    "Скорее нет",
    "Нет",
    "Не рассчитывай на это",
    "Мой ответ — нет",
)

MXID_RE = re.compile(r"@[a-z0-9._=\-/]+:[a-z0-9.\-]+", re.IGNORECASE)

GROUP_ONLY = frozenset({
    "/kick",
    "/ban",
    "/unban",
    "/admins",
    "/staff",
    "/rules",
    "/warn",
    "/mute",
    "/unmute",
    "/muted",
})

DM_ONLY = frozenset({"/add", "/invite", "/grouphelp"})


def short_name(mxid: str) -> str:
    return mxid.split(":")[0].lstrip("@")


def parse_command(text: str, *, group: bool = False) -> tuple[str, str]:
    from setka_bot.text import parse_bot_command

    return parse_bot_command(text, group=group)


def extract_target_mxid(args: str, *, default_domain: str = "matrix.setka-matrix.ru") -> tuple[str | None, str]:
    from feniks.targets import extract_target_mxid as _extract

    return _extract(args, default_domain=default_domain)


def extract_all_mxids(args: str, *, default_domain: str = "matrix.setka-matrix.ru") -> list[str]:
    from feniks.targets import extract_all_mxids as _extract_all

    return _extract_all(args, default_domain=default_domain)


def cmd_time() -> str:
    now = datetime.now(MSK)
    return now.strftime("🕐 Москва: %d.%m.%Y %H:%M")


def cmd_roll(args: str) -> str:
    n = 6
    if args.strip():
        try:
            n = max(2, min(1_000_000, int(args.split()[0])))
        except ValueError:
            return "Использование: /roll [число]"
    return f"🎲 {random.randint(1, n)}"


def cmd_flip() -> str:
    return random.choice(("🪙 Орёл", "🪙 Решка"))


def cmd_choose(args: str) -> str:
    if not args:
        return "Использование: /choose вариант1 | вариант2 | …"
    options = [o.strip() for o in re.split(r"[|;,]", args) if o.strip()]
    if len(options) < 2:
        return "Нужно минимум 2 варианта через |"
    return f"→ {random.choice(options)}"


def cmd_8ball(args: str) -> str:
    if not args.strip():
        return "Спросите: /8ball сдам ли я экзамен?"
    return f"🎱 {random.choice(EIGHT_BALL)}"


def help_main(is_dm: bool, bot_hint: str) -> str:
    lines = [
        f"{BOT_NAME} — бот для чатов Setka (как Iris / Rose).",
        "",
        "ЛС: команды без упоминания.",
        f"Группа: /команда (только со слэшем, без @{bot_hint})",
        "",
        "📌 Основное: /help /ping /id /time",
        "🎲 Развлечения: /ship /pisyun /rate /iq /hack /kiss /hug",
        "   /roast /compliment /marry /divorce /coffee /who",
        "   /roll /flip /choose /8ball",
    ]
    if is_dm:
        lines.extend([
            "",
            "➕ В группу: /add — как пригласить меня",
        ])
    else:
        lines.extend([
            "",
            "🛡 Модерация: /kick /ban /unban /warn /admins /rules",
            "   (нужны права у вас и у бота)",
        ])
    lines.append(f"\nВерсия {__version__}")
    return "\n".join(lines)


def help_fun() -> str:
    return """🎲 Развлечения

/ship @a @b — совместимость (или /ship @b, /slug — то же)
/pisyun — ежедневный замер (1 раз/день)
/rate [текст] — оценка 0–100% (1 раз/день)
/iq [@user] — IQ (1 раз/день)
/hack [@user] — «взлом»
/kiss /hug @user
/roast /compliment [@user]
/marry /divorce @user
/coffee — настроение дня (1 раз/день)
/who [@user] — кто ты в чате
/roll /flip /choose /8ball"""


def help_mod() -> str:
    return """🛡 Модерация (только группа)

/kick @user [причина] — или ответьте на сообщение + /kick
/ban @user [причина]
/unban @user
/warn @user причина
/mute @user [причина] — или ответ на сообщение + /mute
/unmute @user — снять мут
/muted — кто в муте
/admins — список модераторов
/rules — правила

@user можно без домена: @evxrst

Нужно:
• ваш уровень ≥ порога kick/ban
• у бота тоже есть права модератора
• цель ниже вас по уровню"""


def help_add(bot_mxid: str) -> str:
    return f"""➕ Как добавить {BOT_NAME} в группу

1. Откройте комнату → Участники → Пригласить
2. Найдите: {bot_mxid}
3. Пригласите бота и дождитесь, пока он войдёт

Для /kick и /ban:
• Настройки комнаты → Права
• Выдайте боту уровень ≥ 50 (модератор)

В группе пишите:
/help
/ship @user

Я приму инвайт автоматически."""


def main_keyboard(is_dm: bool) -> dict:
    rows = [
        [
            {"text": "🎲 Развлечения", "callback_data": "/helpfun"},
            {"text": "🛡 Модерация", "callback_data": "/helpmod"},
        ],
        [
            {"text": "Пинг", "callback_data": "/ping"},
            {"text": "Шип", "callback_data": "/ship"},
        ],
    ]
    if is_dm:
        rows.insert(0, [{"text": "➕ В группу", "callback_data": "/add"}])
    rows.append([{"text": "Справка", "callback_data": "/help"}])
    return {"inline_keyboard": rows}


def fun_keyboard() -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "Шип", "callback_data": "/ship"},
                {"text": "Писюн", "callback_data": "/pisyun"},
            ],
            [
                {"text": "Rate", "callback_data": "/rate"},
                {"text": "Кофе", "callback_data": "/coffee"},
            ],
            [{"text": "Назад", "callback_data": "/help"}],
        ]
    }
