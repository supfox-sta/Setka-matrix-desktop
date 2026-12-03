"""Feniks — чат-бот Setka (Iris / Rose)."""

from __future__ import annotations

import asyncio
import logging
import os
import random

import aiohttp

from setka_bot import SetkaBot, load_bot_key_from_env
from feniks.compat import strip_bom

from feniks.commands import (
    BOT_NAME,
    bot_username_hint,
    DM_ONLY,
    GROUP_ONLY,
    cmd_8ball,
    cmd_choose,
    cmd_flip,
    cmd_roll,
    cmd_time,
    extract_target_mxid,
    fun_keyboard,
    help_add,
    help_fun,
    help_main,
    help_mod,
    main_keyboard,
)
from feniks.context import MessageContext, bot_mxid, homeserver_domain
from feniks.daily import DailyLimiter
from feniks.mute import MuteStore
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
from feniks.matrix_mod import ban_user, kick_user, unban_user
from feniks.matrix_room import fetch_joined_members, fetch_power_levels, guess_is_dm, list_staff
from feniks.parse import parse_incoming_message
from feniks.permissions import check_mod_action
from feniks.targets import reply_to_event_id, resolve_mod_target
from feniks.tidy import TidyChat

logger = logging.getLogger("feniks")

DAILY_COMMANDS = frozenset({"/pisyun", "/rate", "/iq", "/hack", "/coffee"})


class FeniksApp:
    def __init__(self, bot: SetkaBot, session: aiohttp.ClientSession):
        self._bot = bot
        self._session = session
        self._chat = TidyChat(bot, is_dm=self._is_dm)
        self._auth = getattr(bot, "auth", None) or bot._auth
        self._homeserver = bot.creds.homeserver
        self._bot_id = bot_mxid(bot.creds)
        self._domain = homeserver_domain(self._homeserver)
        self._daily = DailyLimiter()
        self._mutes = MuteStore()
        self._dm_cache: dict[str, bool] = {}

    async def _is_dm(self, chat_id: str) -> bool:
        if chat_id not in self._dm_cache:
            self._dm_cache[chat_id] = await guess_is_dm(
                self._auth,
                self._homeserver,
                chat_id,
                self._bot_id,
                self._session,
            )
        return self._dm_cache[chat_id]

    async def _ctx(self, msg: dict) -> MessageContext | None:
        chat_id = str(msg["chat_id"])
        is_dm = await self._is_dm(chat_id)
        parsed = parse_incoming_message(msg, bot_mxid=self._bot_id, is_dm=is_dm)
        if parsed is None:
            return None
        text, cmd, args = parsed
        return MessageContext(
            chat_id=chat_id,
            message_id=str(msg.get("message_id") or ""),
            sender=str((msg.get("from") or {}).get("user_id") or "?"),
            text=text,
            cmd=cmd,
            args=args,
            is_dm=is_dm,
            reply_to_event_id=reply_to_event_id(msg),
        )

    async def _require_group(self, ctx: MessageContext) -> bool:
        if await self._is_dm(ctx.chat_id):
            await self._chat.reply(
                ctx.chat_id,
                f"Команда {ctx.cmd} только для групп.\n/add — как добавить меня в комнату.",
                replace=True,
            )
            return False
        return True

    async def _require_dm(self, ctx: MessageContext) -> bool:
        if not await self._is_dm(ctx.chat_id):
            await self._chat.reply(
                ctx.chat_id,
                f"Команда {ctx.cmd} только в личке с ботом.",
                replace=True,
            )
            return False
        return True

    async def _daily_guard(self, ctx: MessageContext) -> bool:
        if ctx.cmd not in DAILY_COMMANDS:
            return True
        if not self._daily.can_use(ctx.chat_id, ctx.sender, ctx.cmd):
            await self._chat.reply(
                ctx.chat_id,
                self._daily.next_in(ctx.chat_id, ctx.sender, ctx.cmd),
                replace=True,
            )
            return False
        self._daily.mark_used(ctx.chat_id, ctx.sender, ctx.cmd)
        return True

    def _resolve_target(self, ctx: MessageContext, required: bool = False) -> str | None:
        target, _ = extract_target_mxid(ctx.args, default_domain=self._domain)
        if target:
            return target
        if required:
            return None
        return ctx.sender

    async def _mod_target(
        self,
        ctx: MessageContext,
        msg: dict,
        *,
        usage: str,
    ) -> tuple[str | None, str]:
        return await resolve_mod_target(
            msg,
            ctx.args,
            auth=self._auth,
            homeserver=self._homeserver,
            session=self._session,
            default_domain=self._domain,
        )

    async def _mod_action(
        self,
        ctx: MessageContext,
        msg: dict,
        action: str,
        executor,
    ) -> None:
        if not await self._require_group(ctx):
            return
        target, reason = await self._mod_target(
            ctx,
            msg,
            usage=f"/{action} @user [причина]",
        )
        if not target:
            hint = "или ответьте на сообщение и напишите /" + action
            await self._chat.reply(
                ctx.chat_id,
                f"Использование: /{action} @user [причина]\n{hint}",
                replace=True,
            )
            return

        pl = await fetch_power_levels(self._auth, self._homeserver, ctx.chat_id, self._session)
        ok, msg = check_mod_action(
            pl or {},
            actor_id=ctx.sender,
            bot_id=self._bot_id,
            target_id=target,
            action=action,
        )
        if not ok:
            await self._chat.reply(ctx.chat_id, f"❌ {msg}", replace=True)
            return

        success, detail = await executor(target, reason or None)
        await self._chat.reply(
            ctx.chat_id,
            f"{'✅' if success else '❌'} {detail}",
            replace=True,
        )

    async def handle(self, msg: dict) -> None:
        sender = str((msg.get("from") or {}).get("user_id") or "")
        if sender == self._bot_id:
            return

        raw_preview = strip_bom(str(msg.get("text") or msg.get("body") or ""))[:120]
        logger.info("incoming from %s room %s: %s", sender, msg.get("chat_id"), raw_preview)

        chat_id = str(msg.get("chat_id") or "")
        is_dm = await self._is_dm(chat_id)
        if not is_dm and self._mutes.is_muted(chat_id, sender):
            message_id = str(msg.get("message_id") or "")
            if message_id:
                await self._chat.consume_user(chat_id, message_id)
            return

        try:
            await self._handle_command(msg, is_dm=is_dm)
        except Exception:
            logger.exception("handle failed for %s in %s", sender, chat_id)

    async def _handle_command(self, msg: dict, *, is_dm: bool) -> None:
        ctx = await self._ctx(msg)
        if ctx is None:
            logger.debug("skip empty context room %s", msg.get("chat_id"))
            return

        if not ctx.cmd:
            logger.debug("skip non-command in %s (dm=%s): %r", ctx.chat_id, ctx.is_dm, ctx.text)
            if ctx.is_dm:
                await self._chat.reply(ctx.chat_id, "Команды начинаются с /. /help")
                await self._chat.consume_user(ctx.chat_id, ctx.message_id)
            return

        logger.info("command %s from %s (reply_to=%s)", ctx.cmd, ctx.sender, ctx.reply_to_event_id)

        if ctx.cmd in GROUP_ONLY and ctx.is_dm:
            await self._require_group(ctx)
            return

        if ctx.cmd in DM_ONLY and not ctx.is_dm:
            await self._require_dm(ctx)
            return

        if ctx.cmd in DAILY_COMMANDS and not await self._daily_guard(ctx):
            return

        # --- routing ---
        if ctx.cmd in ("/start", "/help"):
            self._chat.forget_chat(ctx.chat_id)
            hint = bot_username_hint(self._bot_id)
            await self._chat.reply(
                ctx.chat_id,
                f"Привет! Я {BOT_NAME} 🔥\n\n{help_main(ctx.is_dm, hint)}",
                reply_markup=main_keyboard(ctx.is_dm),
            )
        elif ctx.cmd in ("/helpfun",):
            await self._chat.reply(ctx.chat_id, help_fun(), reply_markup=fun_keyboard())
        elif ctx.cmd in ("/helpmod",):
            if ctx.is_dm:
                await self._chat.reply(
                    ctx.chat_id,
                    "Модерация работает в группах.\n/add — как меня туда добавить.",
                    replace=True,
                )
            else:
                await self._chat.reply(ctx.chat_id, help_mod(), replace=True)
        elif ctx.cmd in ("/add", "/invite", "/grouphelp"):
            await self._chat.reply(
                ctx.chat_id,
                help_add(self._bot_id),
                reply_markup=main_keyboard(True),
            )
        elif ctx.cmd == "/ping":
            await self._chat.reply(ctx.chat_id, "🏓 pong", replace=True)
        elif ctx.cmd == "/id":
            kind = "ЛС" if ctx.is_dm else "Группа"
            await self._chat.reply(
                ctx.chat_id,
                f"Вы: {ctx.sender}\nКомната: {ctx.chat_id}\nТип: {kind}",
                replace=True,
            )
        elif ctx.cmd == "/time":
            await self._chat.reply(ctx.chat_id, cmd_time(), replace=True)
        elif ctx.cmd == "/roll":
            await self._chat.reply(ctx.chat_id, cmd_roll(ctx.args), replace=True)
        elif ctx.cmd == "/flip":
            await self._chat.reply(ctx.chat_id, cmd_flip(), replace=True)
        elif ctx.cmd == "/choose":
            await self._chat.reply(ctx.chat_id, cmd_choose(ctx.args), replace=True)
        elif ctx.cmd == "/8ball":
            await self._chat.reply(ctx.chat_id, cmd_8ball(ctx.args), replace=True)
        elif ctx.cmd == "/ship":
            ship_args = ctx.args
            if not ship_args.strip() and not ctx.is_dm:
                members = await fetch_joined_members(
                    self._auth,
                    self._homeserver,
                    ctx.chat_id,
                    self._session,
                )
                others = [m for m in members if m not in (ctx.sender, self._bot_id)]
                if len(others) >= 2:
                    ship_args = " ".join(random.sample(others, 2))
                elif len(others) == 1:
                    ship_args = others[0]
            await self._chat.reply(
                ctx.chat_id,
                cmd_ship(ctx.sender, ship_args, default_domain=self._domain),
                replace=True,
            )
        elif ctx.cmd == "/pisyun":
            await self._chat.reply(ctx.chat_id, cmd_pisyun(ctx.sender, ctx.chat_id), replace=True)
        elif ctx.cmd == "/rate":
            await self._chat.reply(
                ctx.chat_id,
                cmd_rate(ctx.args, ctx.sender, ctx.chat_id),
                replace=True,
            )
        elif ctx.cmd == "/iq":
            target = self._resolve_target(ctx)
            await self._chat.reply(ctx.chat_id, cmd_iq(target or ctx.sender), replace=True)
        elif ctx.cmd == "/hack":
            target = self._resolve_target(ctx)
            await self._chat.reply(ctx.chat_id, cmd_hack(target or ctx.sender), replace=True)
        elif ctx.cmd == "/kiss":
            target = self._resolve_target(ctx, required=True)
            if not target:
                await self._chat.reply(ctx.chat_id, "/kiss @user:server", replace=True)
            else:
                await self._chat.reply(ctx.chat_id, cmd_kiss(ctx.sender, target), replace=True)
        elif ctx.cmd == "/hug":
            target = self._resolve_target(ctx, required=True)
            if not target:
                await self._chat.reply(ctx.chat_id, "/hug @user:server", replace=True)
            else:
                await self._chat.reply(ctx.chat_id, cmd_hug(ctx.sender, target), replace=True)
        elif ctx.cmd == "/roast":
            target = self._resolve_target(ctx)
            await self._chat.reply(ctx.chat_id, cmd_roast(target or ctx.sender), replace=True)
        elif ctx.cmd == "/compliment":
            target = self._resolve_target(ctx)
            await self._chat.reply(ctx.chat_id, cmd_compliment(target or ctx.sender), replace=True)
        elif ctx.cmd == "/marry":
            target = self._resolve_target(ctx, required=True)
            if not target:
                await self._chat.reply(ctx.chat_id, "/marry @user:server", replace=True)
            else:
                await self._chat.reply(ctx.chat_id, cmd_marry(ctx.sender, target), replace=True)
        elif ctx.cmd == "/divorce":
            target = self._resolve_target(ctx, required=True)
            if not target:
                await self._chat.reply(ctx.chat_id, "/divorce @user:server", replace=True)
            else:
                await self._chat.reply(ctx.chat_id, cmd_divorce(ctx.sender, target), replace=True)
        elif ctx.cmd == "/coffee":
            await self._chat.reply(ctx.chat_id, cmd_coffee(ctx.sender, ctx.chat_id), replace=True)
        elif ctx.cmd == "/who":
            target = self._resolve_target(ctx)
            await self._chat.reply(ctx.chat_id, cmd_who(target or ctx.sender), replace=True)
        elif ctx.cmd == "/rules":
            if not await self._require_group(ctx):
                pass
            else:
                await self._chat.reply(
                    ctx.chat_id,
                    rules_text(bot_username_hint(self._bot_id)),
                    replace=True,
                )
        elif ctx.cmd in ("/admins", "/staff"):
            if await self._require_group(ctx):
                staff = await list_staff(
                    self._auth,
                    self._homeserver,
                    ctx.chat_id,
                    self._session,
                )
                if not staff:
                    await self._chat.reply(ctx.chat_id, "Не удалось получить список модераторов.", replace=True)
                else:
                    lines = ["👮 Модераторы и админы:"]
                    for mxid, pl in staff[:15]:
                        lines.append(f"• {mxid} (PL {pl})")
                    if len(staff) > 15:
                        lines.append(f"… и ещё {len(staff) - 15}")
                    await self._chat.reply(ctx.chat_id, "\n".join(lines), replace=True)
        elif ctx.cmd == "/warn":
            if await self._require_group(ctx):
                target, reason = await self._mod_target(
                    ctx,
                    msg,
                    usage="/warn @user причина",
                )
                if not target:
                    await self._chat.reply(
                        ctx.chat_id,
                        "Использование: /warn @user причина\nили ответ на сообщение + /warn причина",
                        replace=True,
                    )
                else:
                    pl = await fetch_power_levels(
                        self._auth,
                        self._homeserver,
                        ctx.chat_id,
                        self._session,
                    )
                    ok, err = check_mod_action(
                        pl or {},
                        actor_id=ctx.sender,
                        bot_id=self._bot_id,
                        target_id=target,
                        action="kick",
                    )
                    if not ok:
                        await self._chat.reply(ctx.chat_id, f"❌ {err}", replace=True)
                    else:
                        await self._chat.reply(ctx.chat_id, cmd_warn(target, reason), replace=True)
        elif ctx.cmd == "/mute":
            if await self._require_group(ctx):
                target, reason = await self._mod_target(ctx, msg, usage="/mute @user")
                if not target:
                    await self._chat.reply(
                        ctx.chat_id,
                        "Использование: /mute @user [причина]\nили ответ на сообщение + /mute",
                        replace=True,
                    )
                else:
                    pl = await fetch_power_levels(
                        self._auth,
                        self._homeserver,
                        ctx.chat_id,
                        self._session,
                    )
                    ok, err = check_mod_action(
                        pl or {},
                        actor_id=ctx.sender,
                        bot_id=self._bot_id,
                        target_id=target,
                        action="kick",
                    )
                    if not ok:
                        await self._chat.reply(ctx.chat_id, f"❌ {err}", replace=True)
                    else:
                        self._mutes.mute(ctx.chat_id, target, by=ctx.sender, reason=reason)
                        await self._chat.reply(
                            ctx.chat_id,
                            f"🔇 Мут для {target}. Сообщения удаляются до /unmute.",
                            replace=True,
                        )
        elif ctx.cmd == "/unmute":
            if await self._require_group(ctx):
                target, _ = await self._mod_target(ctx, msg, usage="/unmute @user")
                if not target:
                    await self._chat.reply(
                        ctx.chat_id,
                        "Использование: /unmute @user\nили ответ на сообщение + /unmute",
                        replace=True,
                    )
                elif self._mutes.unmute(ctx.chat_id, target):
                    await self._chat.reply(ctx.chat_id, f"🔊 Снят мут с {target}.", replace=True)
                else:
                    await self._chat.reply(ctx.chat_id, f"{target} не в муте.", replace=True)
        elif ctx.cmd == "/muted":
            if await self._require_group(ctx):
                items = self._mutes.list_muted(ctx.chat_id)
                if not items:
                    await self._chat.reply(ctx.chat_id, "Никто не в муте.", replace=True)
                else:
                    lines = ["🔇 В муте:"]
                    for mxid, meta in items[:20]:
                        reason = str(meta.get("reason") or "").strip()
                        extra = f" — {reason}" if reason else ""
                        lines.append(f"• {mxid}{extra}")
                    await self._chat.reply(ctx.chat_id, "\n".join(lines), replace=True)
        elif ctx.cmd == "/kick":
            await self._mod_action(
                ctx,
                msg,
                "kick",
                lambda t, r: kick_user(
                    self._auth,
                    self._homeserver,
                    room_id=ctx.chat_id,
                    user_id=t,
                    reason=r,
                    session=self._session,
                ),
            )
        elif ctx.cmd == "/ban":
            await self._mod_action(
                ctx,
                msg,
                "ban",
                lambda t, r: ban_user(
                    self._auth,
                    self._homeserver,
                    room_id=ctx.chat_id,
                    user_id=t,
                    reason=r,
                    session=self._session,
                ),
            )
        elif ctx.cmd == "/unban":
            await self._mod_action(
                ctx,
                msg,
                "unban",
                lambda t, r: unban_user(
                    self._auth,
                    self._homeserver,
                    room_id=ctx.chat_id,
                    user_id=t,
                    reason=r,
                    session=self._session,
                ),
            )
        else:
            await self._chat.reply(
                ctx.chat_id,
                f"Неизвестная команда {ctx.cmd}\n/help",
                replace=True,
            )

        if ctx.is_dm:
            await self._chat.consume_user(ctx.chat_id, ctx.message_id)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    creds = load_bot_key_from_env()
    logger.info("Starting %s (%s) on %s", BOT_NAME, bot_mxid(creds), creds.homeserver)

    async with aiohttp.ClientSession() as http:
        bot = SetkaBot(creds, session=http)
        app = FeniksApp(bot, http)
        use_matrix_sync = os.environ.get("SETKA_BOT_MATRIX_SYNC", "1").lower() not in (
            "0",
            "false",
            "no",
        )
        await bot.run(app.handle, use_matrix_sync=use_matrix_sync)


def run() -> None:
    if not os.environ.get("SETKA_BOT_KEY"):
        raise SystemExit("Set SETKA_BOT_KEY=login:password:setka_…")
    asyncio.run(main())
