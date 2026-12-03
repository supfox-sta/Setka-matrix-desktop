"""Развлекательные и «ежедневные» команды (Iris / Rose style)."""

from __future__ import annotations

import hashlib
import random
import re

from feniks.commands import MXID_RE, extract_all_mxids, short_name

SHIP_COMMENTS = (
    "Идеальная пара для совместного сёрфа в ленте.",
    "Судьба свела. Или рандом.",
    "Брак по расчёту… расчёт рандома.",
    "Любовь с первого /sync.",
    "Нужно больше данных, но вайб есть.",
    "Скоро свадьба в общем чате.",
    "Осторожно: высокий уровень мемов.",
)

PISYUN_COMMENTS = (
    "Норм для понедельника.",
    "Главное — характер.",
    "Статистика обновится завтра.",
    "Врачи не советуют мерить в чате.",
    "Рост доверия к боту +1.",
    "На уровне среднего по больнице.",
    "Сегодня удачный день для замеров.",
)

RATE_PREFIX = (
    "На {pct}% круто",
    "Оценка: {pct}% — неплохо",
    "Вердикт: {pct}%",
    "Шанс успеха: {pct}%",
)

IQ_LINES = (
    "Гений чата, но только по вторникам.",
    "200 IQ, 0 мс до ответа.",
    "Мозг загружен на 37%.",
    "Интеллект как Wi‑Fi: то есть, то нет.",
    "IQ выше среднего по группе.",
    "Мыслительный процесс: бип-буп.",
)

HACK_STEPS = (
    "Подключение к matrix.setka-matrix.ru…",
    "Обход E2EE (шутка)…",
    "Скачивание мемов…",
    "Взлом не требуется — пользователь и так всё рассказал.",
    "Готово. Пароль: «не_говори_никому».",
)

MARRY_YES = (
    "💍 Поздравляю! Теперь вы официально в одном чате.",
    "💒 Союз скреплён эмодзи. Дети — реакции.",
    "❤️ Да будет любовь (и уведомления).",
)

RULES_DEFAULT = """📜 Правила (шаблон Feniks)

1. Уважайте участников.
2. Без спама и токсичности.
3. Команды бота в группе — с @{bot}.
4. Модераторы решают спорные случаи.

Настройте свои правила в закрепе — /rules показывает этот шаблон."""


def _stable_daily_pct(room_id: str, user_id: str, salt: str) -> int:
    raw = f"{room_id}:{user_id}:{salt}".encode()
    h = hashlib.sha256(raw).hexdigest()
    return int(h[:8], 16) % 101


def cmd_ship(sender: str, args: str, *, default_domain: str = "matrix.setka-matrix.ru") -> str:
    users = extract_all_mxids(args, default_domain=default_domain)
    if len(users) >= 2:
        a, b = users[0], users[1]
    elif len(users) == 1:
        a, b = sender, users[0]
    else:
        return "Использование: /ship @user1 @user2\nили /ship @user"
    pct = (_stable_daily_pct(a, b, "ship") + random.randint(-7, 7)) % 101
    pct = max(3, min(99, pct))
    hearts = "❤️" * (pct // 20 + 1)
    return (
        f"💘 Шип {short_name(a)} × {short_name(b)}\n"
        f"Совместимость: {pct}% {hearts}\n"
        f"{random.choice(SHIP_COMMENTS)}"
    )


def cmd_pisyun(sender: str, room_id: str) -> str:
    cm = (_stable_daily_pct(room_id, sender, "pisyun") % 35) + 1
    return f"📏 Результат для {short_name(sender)}: {cm} см\n{random.choice(PISYUN_COMMENTS)}"


def cmd_rate(args: str, sender: str, room_id: str) -> str:
    subject = args.strip() or short_name(sender)
    pct = _stable_daily_pct(room_id, sender, f"rate:{subject}")
    line = random.choice(RATE_PREFIX).format(pct=pct)
    return f"⭐ {line}: «{subject}»"


def cmd_iq(target: str) -> str:
    score = random.randint(42, 200)
    return f"🧠 IQ {short_name(target)}: {score}\n{random.choice(IQ_LINES)}"


def cmd_hack(target: str) -> str:
    return f"💻 Взлом {short_name(target)}…\n" + "\n".join(f"• {s}" for s in random.sample(HACK_STEPS, 3))


def cmd_kiss(actor: str, target: str) -> str:
    return f"💋 {short_name(actor)} целует {short_name(target)}. Неловко? Зато мило."


def cmd_hug(actor: str, target: str) -> str:
    return f"🤗 {short_name(actor)} обнимает {short_name(target)}."


def cmd_roast(target: str) -> str:
    roasts = (
        f"{short_name(target)} заходит в чат — и сразу typing…",
        f"{short_name(target)} читает правила. Впервые.",
        f"Если бы мемы были валютой, {short_name(target)} был бы богат.",
        f"{short_name(target)} — единственный, кто ставит реакцию на своё сообщение.",
    )
    return f"🔥 {random.choice(roasts)}"


def cmd_compliment(target: str) -> str:
    lines = (
        f"{short_name(target)} — человек, с которым приятно в одной комнате.",
        f"У {short_name(target)} отличный вайб.",
        f"{short_name(target)} заслуживает печеньку.",
        f"Чат стал лучше, когда пришёл {short_name(target)}.",
    )
    return f"✨ {random.choice(lines)}"


def cmd_marry(actor: str, target: str) -> str:
    if actor == target:
        return "Жениться на себе — смело. Но я пас."
    return random.choice(MARRY_YES) + f"\n{short_name(actor)} + {short_name(target)}"


def cmd_divorce(actor: str, target: str) -> str:
    if actor == target:
        return "Расстаться с собой сложно. Поговорите с Feniks в ЛС."
    return f"💔 {short_name(actor)} и {short_name(target)} больше не в шипе. Свободны."


def cmd_coffee(sender: str, room_id: str) -> str:
    moods = ("эспрессо", "латте", "раф", "американо", "какао", "чай", "декаф")
    mood = moods[_stable_daily_pct(room_id, sender, "coffee") % len(moods)]
    return f"☕ Настроение {short_name(sender)} на сегодня: {mood}."


def cmd_who(target: str) -> str:
    roles = (
        "тайный модератор",
        "главный мемолог",
        "носитель вайба",
        "человек, который всегда «щас отвечу»",
        "король реакций",
        "архивариус чата",
    )
    return f"🎭 {short_name(target)} — {random.choice(roles)}."


def cmd_warn(target: str, reason: str) -> str:
    if not reason:
        reason = "нарушение правил"
    return f"⚠️ Предупреждение для {short_name(target)}: {reason}"


def rules_text(bot_hint: str) -> str:
    return RULES_DEFAULT.format(bot=bot_hint)
