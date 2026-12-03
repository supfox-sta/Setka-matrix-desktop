"""Проверки прав перед модерацией (Rose / Iris style)."""

from __future__ import annotations

from typing import Any

from feniks.matrix_room import user_pl


def _threshold(power_levels: dict[str, Any], key: str, default: int) -> int:
    return int(power_levels.get(key) or default)


def check_mod_action(
    power_levels: dict[str, Any],
    *,
    actor_id: str,
    bot_id: str,
    target_id: str | None,
    action: str,
) -> tuple[bool, str]:
    """
    action: kick | ban | unban
    """
    if not power_levels:
        return False, "Не удалось прочитать права комнаты. Попробуйте позже."

    kick_pl = _threshold(power_levels, "kick", 50)
    ban_pl = _threshold(power_levels, "ban", 50)
    needed_actor = kick_pl if action == "kick" else ban_pl
    if action == "unban":
        needed_actor = ban_pl

    actor_pl = user_pl(power_levels, actor_id)
    bot_pl = user_pl(power_levels, bot_id)

    if bot_pl < needed_actor:
        return (
            False,
            f"У меня нет прав {action} в этой комнате (мой уровень {bot_pl}, нужно ≥{needed_actor}).\n"
            "Попросите админа повысить права бота.",
        )

    if actor_pl < needed_actor:
        return (
            False,
            f"У вас нет прав для /{action} (ваш уровень {actor_pl}, нужно ≥{needed_actor}).",
        )

    if target_id:
        target_pl = user_pl(power_levels, target_id)
        if target_pl >= actor_pl:
            return (
                False,
                f"Нельзя применить /{action} к пользователю с уровнем {target_pl} "
                f"(ваш уровень {actor_pl}).",
            )
        if target_pl >= bot_pl:
            return (
                False,
                f"Я не могу трогать пользователя с уровнем {target_pl} (мой уровень {bot_pl}).",
            )
        if target_id == bot_id:
            return False, "Я не буду кикать сам себя."
        if target_id == actor_id and action in ("kick", "ban"):
            return False, "Самонаказание отключено. Обратитесь к другому модератору."

    return True, ""
