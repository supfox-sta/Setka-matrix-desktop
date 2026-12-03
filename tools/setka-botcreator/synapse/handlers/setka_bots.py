# This file is licensed under the Affero General Public License (AGPL) version 3.
# Copyright (C) 2026

"""Setka Bot API — Telegram-style bots on Matrix."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import secrets
import uuid
from typing import TYPE_CHECKING, Any

from twisted.web.client import readBody
from twisted.web.http_headers import Headers

from synapse.api.constants import EventTypes, Membership, UserTypes
from synapse.api.errors import Codes, SynapseError
from synapse.types import JsonDict, UserID, create_requester
from synapse.metrics.background_process_metrics import run_as_background_process
from synapse.util.async_helpers import make_deferred_yieldable
from synapse.util.duration import Duration

if TYPE_CHECKING:
    from synapse.events import EventBase
    from synapse.server import HomeServer

logger = logging.getLogger(__name__)

BOT_USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9_]{1,30}[a-z0-9]$")
BOT_TOKEN_PREFIX = "setka_"
SETKA_BOT_BUTTONS_KEY = "io.setka.bot.reply_markup"
MAX_UPDATES_PER_POLL = 100
WEBHOOK_TIMEOUT_SEC = 10

BOTCREATOR_DEFAULT_COMMANDS: list[JsonDict] = [
    {"command": "start", "description": "Начать / справка"},
    {"command": "help", "description": "Список команд"},
    {"command": "newbot", "description": "Создать бота"},
    {"command": "mybots", "description": "Мои боты"},
    {"command": "token", "description": "Новый setka-токен"},
    {"command": "newkey", "description": "Новый пароль MAS"},
    {"command": "deletebot", "description": "Удалить бота"},
    {"command": "setwebhook", "description": "Webhook URL"},
    {"command": "setcommands", "description": "Команды бота"},
    {"command": "api", "description": "Справка по Bot API"},
    {"command": "cancel", "description": "Отменить текущий шаг"},
]


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _new_token() -> str:
    return f"{BOT_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"


def _bot_localpart(username: str) -> str:
    base = username.lower().removesuffix("_bot")
    return f"{base}_bot"


def _normalize_setka_username(username: str) -> str:
    """Setka username without ``_bot`` suffix (``bottool_bot`` → ``bottool``)."""
    name = username.strip().lower().lstrip("@").split(":")[0]
    return name.removesuffix("_bot")


def _format_bot_key(localpart: str, password: str, token: str) -> str:
    return f"{localpart}:{password}:{token}"


def _mas_is_configured() -> bool:
    return bool(os.environ.get("SETKA_MAS_ADMIN_TOKEN", "").strip()) or (
        os.environ.get("SETKA_MAS_CLIENT_ID", "").strip()
        and os.environ.get("SETKA_MAS_CLIENT_SECRET", "").strip()
    )


def _mas_agent_is_configured() -> bool:
    return bool(os.environ.get("SETKA_MAS_PROVISION_URL", "").strip()) and bool(
        os.environ.get("SETKA_MAS_PROVISION_TOKEN", "").strip()
    )


_SETKA_BOM = "\ufeff"
_SETKA_MXID_RE = re.compile(r"@[a-z0-9._=\-/]+:[a-z0-9.\-]+", re.IGNORECASE)


def _is_bot_mentioned(body: str, content: JsonDict, bot_user_id: str) -> bool:
    mentions = content.get("m.mentions")
    if isinstance(mentions, dict):
        user_ids = mentions.get("user_ids") or []
        if bot_user_id in user_ids:
            return True
    localpart = UserID.from_string(bot_user_id).localpart
    body_lower = body.replace(_SETKA_BOM, "").lower()
    if f"@{localpart.lower()}" in body_lower:
        return True
    if bot_user_id.lower() in body_lower:
        return True
    # Element Web pill body: "fenik_bot: /cmd" (display name, no @)
    if localpart and re.match(
        rf"^{re.escape(localpart)}\s*:?\s*",
        body.replace(_SETKA_BOM, ""),
        flags=re.IGNORECASE,
    ):
        return True
    formatted = str(content.get("formatted_body") or "")
    if formatted and bot_user_id.lower() in formatted.lower():
        return True
    return False


def _strip_bot_mention(body: str, bot_user_id: str) -> str:
    localpart = UserID.from_string(bot_user_id).localpart
    domain = UserID.from_string(bot_user_id).domain
    rest = body.replace(_SETKA_BOM, "").strip()
    if localpart:
        if domain:
            rest = re.sub(
                rf"@{re.escape(localpart)}:{re.escape(domain)}\s*:?",
                "",
                rest,
                count=1,
                flags=re.IGNORECASE,
            )
        rest = re.sub(
            rf"@{re.escape(localpart)}\s*:?",
            "",
            rest,
            count=1,
            flags=re.IGNORECASE,
        )
    rest = _SETKA_MXID_RE.sub("", rest)
    rest = re.sub(r"^\s*:\s*", "", rest).strip()
    if localpart:
        rest = re.sub(
            rf"^{re.escape(localpart)}\s*:?\s*",
            "",
            rest,
            count=1,
            flags=re.IGNORECASE,
        )
    return rest.replace(_SETKA_BOM, "").strip()


class SetkaBotsHandler:
    def __init__(self, hs: "HomeServer"):
        self._hs = hs
        self._store = hs.get_datastores().main
        self._clock = hs.get_clock()
        self._registration_handler = hs.get_registration_handler()
        self._auth_handler = hs.get_auth_handler()
        self._room_member_handler = hs.get_room_member_handler()
        self._event_creation_handler = hs.get_event_creation_handler()
        self._http_client = hs.get_proxied_http_client()
        self._server_name = hs.hostname
        self._tables_ready = False
        self._bot_user_ids: set[str] = set()
        self._botcreator_service_token = os.environ.get("SETKA_BOTCREATOR_SERVICE_TOKEN", "")
        self._mas_base_url = os.environ.get(
            "SETKA_MAS_URL", "https://auth.setka-matrix.ru"
        ).rstrip("/")

        module_api = hs.get_module_api()
        module_api.register_third_party_rules_callbacks(
            on_new_event=self._on_new_event,
        )
        try:
            module_api.register_spam_checker_callbacks(
                check_event_for_spam=self._check_event_for_spam_enqueue,
            )
            logger.info("Setka bots: spam-checker m.text hook registered")
        except Exception as e:
            logger.warning("Setka bots: spam-checker hook unavailable: %s", e)
        self._clock.looping_call_now(
            lambda: run_as_background_process(
                "setka_bot_reconcile_invites",
                self._hs.hostname,
                self._reconcile_pending_invites,
            ),
            Duration(seconds=30),
        )
        logger.info("Setka bots: on_new_event hook and invite reconcile registered")

    def _admin_profile_requester(self, bot_user_id: str):
        user_id = UserID.from_string(bot_user_id)
        try:
            return create_requester(user_id, authenticated_entity=self._server_name)
        except TypeError:
            return create_requester(user_id)

    async def _clock_sleep_seconds(self, seconds: float) -> None:
        await self._clock.sleep(Duration(seconds=seconds))

    async def _set_bot_display_name(self, bot_user_id: str, display_name: str) -> None:
        label = display_name.strip()
        if not label:
            return
        user_id = UserID.from_string(bot_user_id)
        profile_handler = self._hs.get_profile_handler()
        if hasattr(profile_handler, "set_profile_fields"):
            await profile_handler.set_profile_fields(user_id, displayname=label)
            return
        if hasattr(profile_handler, "set_displayname"):
            requester = self._admin_profile_requester(bot_user_id)
            try:
                await profile_handler.set_displayname(
                    user_id,
                    requester,
                    label,
                    by_admin=True,
                )
            except TypeError:
                await profile_handler.set_displayname(user_id, requester, label)
            return
        await self._store.set_profile_displayname(user_id.localpart, label)

    async def _set_bot_avatar_url(self, bot_user_id: str, avatar_url: str) -> None:
        user_id = UserID.from_string(bot_user_id)
        profile_handler = self._hs.get_profile_handler()
        if hasattr(profile_handler, "set_profile_fields"):
            await profile_handler.set_profile_fields(user_id, avatar_url=avatar_url)
            return
        if hasattr(profile_handler, "set_avatar_url"):
            requester = self._admin_profile_requester(bot_user_id)
            try:
                await profile_handler.set_avatar_url(
                    user_id,
                    requester,
                    avatar_url,
                    by_admin=True,
                )
            except TypeError:
                await profile_handler.set_avatar_url(user_id, requester, avatar_url)
            return
        await self._store.set_profile_avatar_url(user_id.localpart, avatar_url)

    @staticmethod
    def _twisted_headers(headers: dict[str, str] | None) -> Headers:
        raw: dict[bytes, list[bytes]] = {}
        for key, value in (headers or {}).items():
            raw[key.encode("utf-8")] = [value.encode("utf-8")]
        return Headers(raw)

    async def _http_json_request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        data: bytes | None = None,
        json_body: JsonDict | None = None,
    ) -> tuple[int, JsonDict | list[Any]]:
        hdrs = self._twisted_headers(headers)
        payload = data
        if json_body is not None:
            payload = json.dumps(json_body).encode("utf-8")
            hdrs.addRawHeader(b"Content-Type", b"application/json")
        response = await self._http_client.request(
            method,
            url,
            data=payload,
            headers=hdrs,
        )
        body_bytes = await make_deferred_yieldable(readBody(response))
        status = int(response.code)
        if not body_bytes:
            return status, {}
        try:
            parsed = json.loads(body_bytes.decode("utf-8"))
        except json.JSONDecodeError:
            parsed = {}
        return status, parsed

    @staticmethod
    def _extract_mas_access_token(params: JsonDict) -> tuple[JsonDict, str | None]:
        """Pop short-lived Matrix/MAS admin token from dispatch params (from bottool login)."""
        clean = dict(params)
        raw = clean.pop("mas_access_token", None)
        if isinstance(raw, str) and raw.strip():
            return clean, raw.strip()
        return clean, None

    async def _mas_admin_bearer_token(self) -> str:
        """Service MAS PAT / OAuth client — not the Matrix compat token from m.login.password."""
        static = os.environ.get("SETKA_MAS_ADMIN_TOKEN", "").strip()
        if static:
            return static
        client_id = os.environ.get("SETKA_MAS_CLIENT_ID", "").strip()
        client_secret = os.environ.get("SETKA_MAS_CLIENT_SECRET", "").strip()
        if not client_id or not client_secret:
            raise SynapseError(
                503,
                "MAS service credentials missing: set SETKA_MAS_ADMIN_TOKEN or CLIENT_ID+SECRET",
                Codes.UNKNOWN,
            )
        basic = base64.b64encode(f"{client_id}:{client_secret}".encode("utf-8")).decode("ascii")
        status, data = await self._http_json_request(
            "POST",
            f"{self._mas_base_url}/oauth2/token",
            headers={
                "Authorization": f"Basic {basic}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data=b"grant_type=client_credentials&scope=urn:mas:admin",
        )
        if status >= 400 or not isinstance(data, dict):
            raise SynapseError(
                502,
                f"MAS oauth2/token failed (HTTP {status}): {data}",
                Codes.UNKNOWN,
            )
        token = str(data.get("access_token") or "").strip()
        if not token:
            raise SynapseError(502, "MAS oauth2/token returned no access_token", Codes.UNKNOWN)
        return token

    async def _mas_find_user_id(self, username: str, admin_token: str) -> str:
        # Match admin panel search (no status filter — pending users must be found too).
        search_url = (
            f"{self._mas_base_url}/api/admin/v1/users"
            f"?page[first]=20&filter[search]={username}&count=true"
        )
        status, data = await self._http_json_request(
            "GET",
            search_url,
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        if status >= 400 or not isinstance(data, dict):
            raise SynapseError(
                502,
                f"MAS user lookup failed (HTTP {status}): {data}",
                Codes.UNKNOWN,
            )
        for item in data.get("data") or []:
            if not isinstance(item, dict):
                continue
            attrs = item.get("attributes") or {}
            if str(attrs.get("username", "")).lower() == username.lower():
                mas_id = str(item.get("id") or "").strip()
                if mas_id:
                    return mas_id
        raise SynapseError(404, f"MAS user not found: {username}", Codes.NOT_FOUND)

    async def _mas_create_user(self, username: str, display_name: str | None) -> None:
        """POST /api/admin/v1/users — provisions Matrix user on Synapse via MAS."""
        admin_token = await self._mas_admin_bearer_token()
        status, data = await self._http_json_request(
            "POST",
            f"{self._mas_base_url}/api/admin/v1/users",
            headers={"Authorization": f"Bearer {admin_token}"},
            # Admin panel sends only username; display name is set on Synapse profile.
            json_body={"username": username},
        )
        if status in (200, 201):
            logger.info("MAS user created: %s", username)
            return
        if status == 409:
            logger.info("MAS user already exists: %s", username)
            return
        raise SynapseError(
            502,
            f"MAS create user failed (HTTP {status}): {data}",
            Codes.UNKNOWN,
        )

    async def _mas_set_password(self, username: str, password: str) -> None:
        admin_token = await self._mas_admin_bearer_token()
        mas_user_id = await self._mas_find_user_id(username, admin_token)
        status, data = await self._http_json_request(
            "POST",
            f"{self._mas_base_url}/api/admin/v1/users/{mas_user_id}/set-password",
            headers={"Authorization": f"Bearer {admin_token}"},
            json_body={"password": password},
        )
        if status not in (200, 204):
            raise SynapseError(
                502,
                f"MAS set-password failed (HTTP {status}): {data}",
                Codes.UNKNOWN,
            )
        logger.info("MAS password set for %s", username)

    async def _mas_set_password_with_retry(self, username: str, password: str) -> None:
        for attempt in range(6):
            try:
                await self._mas_set_password(username, password)
                return
            except SynapseError as e:
                if e.code != 404 or attempt >= 5:
                    raise
                await self._clock_sleep_seconds(0.5 * (attempt + 1))
        raise SynapseError(404, f"MAS user not found: {username}", Codes.NOT_FOUND)

    async def _mas_agent_request(self, path: str, body: JsonDict) -> JsonDict:
        """Call setka-mas-agent on the MAS host (mas-cli over HTTP, LAN)."""
        base = os.environ.get("SETKA_MAS_PROVISION_URL", "").rstrip("/")
        token = os.environ.get("SETKA_MAS_PROVISION_TOKEN", "").strip()
        status, data = await self._http_json_request(
            "POST",
            f"{base}{path}",
            headers={"Authorization": f"Bearer {token}"},
            json_body=body,
        )
        if status >= 400 or not isinstance(data, dict) or not data.get("ok"):
            raise SynapseError(
                502,
                f"MAS provision agent failed (HTTP {status}): {data}",
                Codes.UNKNOWN,
            )
        return data

    async def _provision_via_mas_agent(
        self,
        localpart: str,
        bot_user_id: str,
        display_name: str,
        password: str,
    ) -> None:
        label = display_name.strip() or localpart
        await self._mas_agent_request(
            "/provision",
            {
                "localpart": localpart,
                "password": password,
                "display_name": label,
            },
        )
        await self._ensure_synapse_bot_user(localpart, bot_user_id, label, password)
        await self._ensure_synapse_bot_type(bot_user_id)
        try:
            await self._set_bot_display_name(bot_user_id, label)
        except Exception as e:
            logger.warning("Profile display name update failed for %s: %s", bot_user_id, e)

    async def _mas_agent_set_password(self, localpart: str, password: str) -> None:
        await self._mas_agent_request(
            "/set-password",
            {"localpart": localpart, "password": password},
        )

    async def _set_bot_matrix_password(
        self,
        bot_user_id: str,
        password: str,
        *,
        logout_devices: bool = False,
    ) -> None:
        """
        Set bot login password for ``m.login.password``.

        On MAS homeservers the password must exist in MAS (Synapse ``set_password`` alone
        is not enough). When ``SETKA_MAS_*`` is configured we always sync MAS too.
        """
        localpart = UserID.from_string(bot_user_id).localpart
        if _mas_agent_is_configured():
            await self._mas_agent_set_password(localpart, password)
            try:
                await self._auth_handler.set_password(
                    bot_user_id,
                    password,
                    logout_devices=logout_devices,
                )
            except Exception as e:
                logger.warning(
                    "Synapse set_password after MAS agent for %s (%s)",
                    bot_user_id,
                    e,
                )
            return

        errors: list[str] = []
        synapse_ok = False
        mas_ok = False

        try:
            await self._auth_handler.set_password(
                bot_user_id,
                password,
                logout_devices=logout_devices,
            )
            synapse_ok = True
        except Exception as e:
            errors.append(f"Synapse: {e}")
            logger.warning("Synapse set_password failed for %s (%s)", bot_user_id, e)

        if _mas_is_configured():
            try:
                await self._mas_set_password_with_retry(localpart, password)
                mas_ok = True
            except SynapseError as e:
                if e.code == 404:
                    try:
                        await self._mas_create_user(localpart, None)
                        await self._mas_set_password_with_retry(localpart, password)
                        mas_ok = True
                    except Exception as e2:
                        errors.append(f"MAS: {e2}")
                        logger.warning(
                            "MAS create/set-password failed for %s (%s)",
                            localpart,
                            e2,
                        )
                else:
                    errors.append(f"MAS: {e}")
                    logger.warning("MAS set-password failed for %s (%s)", localpart, e)
            except Exception as e:
                errors.append(f"MAS: {e}")
                logger.warning("MAS set-password failed for %s (%s)", localpart, e)
        elif not synapse_ok:
            errors.append(
                "MAS not configured on Synapse — set SETKA_MAS_URL + "
                "SETKA_MAS_CLIENT_ID/SECRET (or SETKA_MAS_ADMIN_TOKEN) "
                "in matrix-synapse environment and restart"
            )

        if _mas_is_configured():
            if not mas_ok:
                raise SynapseError(
                    503,
                    "Could not set MAS password for bot. " + "; ".join(errors),
                    Codes.UNKNOWN,
                )
        elif not synapse_ok:
            raise SynapseError(
                503,
                "Could not set bot password. " + "; ".join(errors),
                Codes.UNKNOWN,
            )

    async def _synapse_user_exists(self, bot_user_id: str) -> bool:
        def _txn(txn: Any) -> bool:
            txn.execute("SELECT 1 FROM users WHERE name = ?", (bot_user_id,))
            return txn.fetchone() is not None

        return await self._store.db_pool.runInteraction("setka_user_exists", _txn)

    async def _mas_user_exists(self, localpart: str) -> bool:
        if not _mas_is_configured():
            return False
        try:
            admin_token = await self._mas_admin_bearer_token()
            await self._mas_find_user_id(localpart, admin_token)
            return True
        except SynapseError as e:
            if e.code == 404:
                return False
            raise

    async def _ensure_synapse_bot_type(self, bot_user_id: str) -> None:
        """Mark Synapse user as bot (after MAS created a normal user)."""

        def _txn(txn: Any) -> bool:
            txn.execute("SELECT user_type FROM users WHERE name = ?", (bot_user_id,))
            row = txn.fetchone()
            if not row:
                return False
            if str(row[0]) == UserTypes.BOT:
                return True
            txn.execute(
                "UPDATE users SET user_type = ? WHERE name = ?",
                (UserTypes.BOT, bot_user_id),
            )
            return True

        ok = await self._store.db_pool.runInteraction("setka_set_bot_type", _txn)
        if not ok:
            raise SynapseError(
                502,
                f"Synapse user missing: {bot_user_id}",
                Codes.NOT_FOUND,
            )

    async def _admin_register_bot_user(
        self,
        localpart: str,
        bot_user_id: str,
        display_name: str,
        password: str,
    ) -> None:
        """Register bot via Synapse RegistrationHandler (Synapse 1.145+: password_hash)."""
        label = display_name.strip() or localpart
        password_hash = await self._auth_handler.hash(password)
        await self._registration_handler.register_user(
            localpart=localpart,
            password_hash=password_hash,
            user_type=UserTypes.BOT,
            default_display_name=label,
            by_admin=True,
            approved=True,
        )
        await self._ensure_synapse_bot_type(bot_user_id)
        await self._set_bot_matrix_password(bot_user_id, password)

    async def _ensure_synapse_bot_user(
        self,
        localpart: str,
        bot_user_id: str,
        display_name: str,
        password: str,
    ) -> None:
        """Wait for MAS→Synapse sync, then ensure user exists and is user_type=bot."""
        label = display_name.strip() or localpart

        for attempt in range(12):
            if await self._synapse_user_exists(bot_user_id):
                await self._ensure_synapse_bot_type(bot_user_id)
                return
            if attempt < 11:
                await self._clock_sleep_seconds(0.5 * (attempt + 1))

        logger.warning(
            "Synapse user %s still missing after MAS; trying Synapse register_user",
            bot_user_id,
        )
        try:
            await self._admin_register_bot_user(localpart, bot_user_id, label, password)
        except Exception as e:
            logger.warning("Synapse register_user failed for %s: %s", bot_user_id, e)

        for attempt in range(6):
            if await self._synapse_user_exists(bot_user_id):
                await self._ensure_synapse_bot_type(bot_user_id)
                return
            if attempt < 5:
                await self._clock_sleep_seconds(0.5 * (attempt + 1))

        raise SynapseError(
            502,
            (
                f"Matrix user {bot_user_id} exists in MAS but not in Synapse. "
                f"Delete {localpart} in MAS admin or ask server admin."
            ),
            Codes.UNKNOWN,
        )

    async def _provision_bot_matrix_user(
        self,
        localpart: str,
        bot_user_id: str,
        display_name: str,
        password: str,
    ) -> None:
        """
        Create bot Matrix account.

        Preferred on Setka (MAS auth):
        1. ``SETKA_MAS_PROVISION_URL`` — HTTP agent on MAS host (``mas-cli``)
        2. ``SETKA_MAS_*`` — MAS admin OAuth/PAT HTTP API
        3. Synapse ``register_user`` — dev / non-MAS only (login will not work on MAS HS)
        """
        label = display_name.strip() or localpart

        if _mas_agent_is_configured():
            logger.info("Setka bot provision via MAS agent (mas-cli): %s", localpart)
            await self._provision_via_mas_agent(localpart, bot_user_id, label, password)
            return

        if _mas_is_configured():
            logger.info("Setka bot provision via MAS admin HTTP API: %s", localpart)
            await self._mas_create_user(localpart, label)
            await self._mas_set_password_with_retry(localpart, password)
            await self._ensure_synapse_bot_user(localpart, bot_user_id, label, password)
            try:
                await self._set_bot_display_name(bot_user_id, label)
            except Exception as e:
                logger.warning("Profile display name update failed for %s: %s", bot_user_id, e)
            return

        reg_error: Exception | None = None
        try:
            logger.info("Setka bot provision via Synapse register_user: %s", localpart)
            await self._admin_register_bot_user(localpart, bot_user_id, label, password)
            try:
                await self._set_bot_display_name(bot_user_id, label)
            except Exception as e:
                logger.warning("Profile display name update failed for %s: %s", bot_user_id, e)
            return
        except Exception as e:
            reg_error = e
            logger.warning("Synapse register_user failed for %s: %s", bot_user_id, e)
            if await self._synapse_user_exists(bot_user_id):
                await self._set_bot_matrix_password(bot_user_id, password)
                await self._ensure_synapse_bot_type(bot_user_id)
                return

        raise SynapseError(
            502,
            (
                f"Could not provision bot {bot_user_id}: {reg_error}. "
                "Configure SETKA_MAS_PROVISION_URL on Synapse or run mas/provision-bot.sh on MAS."
            ),
            Codes.UNKNOWN,
        )

    async def _should_deliver_message_to_bot(
        self,
        *,
        room_id: str,
        bot_user_id: str,
        body: str,
        content: JsonDict,
        bots_in_room: list[str],
        msgtype: str = "m.text",
    ) -> tuple[bool, str]:
        """DM: all text/images. Group: ``/commands`` or @mention."""
        try:
            members = await self._store.get_users_in_room(room_id)
        except Exception:
            members = []
        member_count = len(members)
        is_dm = member_count == 2 and bot_user_id in members
        if msgtype == "m.image":
            if is_dm or member_count <= 2:
                return True, body
            return False, body
        if is_dm:
            return True, body
        if member_count <= 2:
            return True, body
        normalized = body.replace(_SETKA_BOM, "").strip()
        if normalized.startswith("/"):
            return True, body
        # Element pill body: "fenik_bot: /ping" (no leading slash in body)
        if ": " in normalized:
            _head, tail = normalized.split(": ", 1)
            if tail.strip().startswith("/"):
                return True, tail.strip()
        if _is_bot_mentioned(body, content, bot_user_id):
            return True, _strip_bot_mention(body, bot_user_id)
        return False, body

    async def _ensure_tables(self) -> None:
        if self._tables_ready:
            return

        def _txn(txn: Any) -> None:
            txn.execute(
                """
                CREATE TABLE IF NOT EXISTS setka_bots (
                    bot_id TEXT NOT NULL PRIMARY KEY,
                    owner_user_id TEXT NOT NULL,
                    bot_user_id TEXT NOT NULL UNIQUE,
                    username TEXT NOT NULL UNIQUE,
                    display_name TEXT NOT NULL,
                    token_hash TEXT NOT NULL,
                    webhook_url TEXT,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at BIGINT NOT NULL,
                    updated_at BIGINT NOT NULL
                )
                """
            )
            txn.execute(
                """
                CREATE INDEX IF NOT EXISTS setka_bots_owner_idx
                ON setka_bots (owner_user_id)
                """
            )
            txn.execute(
                """
                CREATE TABLE IF NOT EXISTS setka_bot_updates (
                    bot_id TEXT NOT NULL,
                    update_id INTEGER NOT NULL,
                    payload TEXT NOT NULL,
                    created_at BIGINT NOT NULL,
                    PRIMARY KEY (bot_id, update_id)
                )
                """
            )
            txn.execute(
                """
                CREATE TABLE IF NOT EXISTS setka_bot_update_offsets (
                    bot_id TEXT NOT NULL PRIMARY KEY,
                    next_update_id INTEGER NOT NULL DEFAULT 1
                )
                """
            )
            txn.execute(
                """
                CREATE TABLE IF NOT EXISTS setka_bot_meta (
                    bot_id TEXT NOT NULL PRIMARY KEY,
                    commands_json TEXT,
                    default_reply_markup_json TEXT
                )
                """
            )

        await self._store.db_pool.runInteraction("setka_bots_create_tables", _txn)
        await self._refresh_bot_user_cache()
        self._tables_ready = True

    async def _refresh_bot_user_cache(self) -> None:
        def _txn(txn: Any) -> set[str]:
            txn.execute(
                "SELECT bot_user_id FROM setka_bots WHERE is_active = 1",
            )
            return {str(row[0]) for row in txn.fetchall()}

        self._bot_user_ids = await self._store.db_pool.runInteraction(
            "setka_bots_refresh_cache",
            _txn,
        )

    async def list_bots(self, owner_user_id: str) -> JsonDict:
        await self._ensure_tables()

        def _txn(txn: Any) -> list[JsonDict]:
            txn.execute(
                """
                SELECT bot_id, bot_user_id, username, display_name, webhook_url, created_at
                FROM setka_bots
                WHERE owner_user_id = ? AND is_active = 1
                ORDER BY created_at DESC
                """,
                (owner_user_id,),
            )
            rows = []
            for bot_id, bot_user_id, username, display_name, webhook_url, created_at in txn.fetchall():
                rows.append(
                    {
                        "bot_id": bot_id,
                        "bot_user_id": bot_user_id,
                        "username": username,
                        "display_name": display_name,
                        "webhook_url": webhook_url,
                        "created_at": int(created_at),
                    }
                )
            return rows

        bots = await self._store.db_pool.runInteraction("setka_bots_list", _txn)
        return {"bots": bots}

    async def create_bot(
        self,
        owner_user_id: str,
        *,
        username: str,
        display_name: str,
    ) -> JsonDict:
        try:
            return await self._create_bot_impl(
                owner_user_id,
                username=username,
                display_name=display_name,
            )
        except SynapseError:
            raise
        except Exception as e:
            logger.exception("Setka create_bot failed for username=%s", username)
            raise SynapseError(502, f"create_bot failed: {e}", Codes.UNKNOWN) from e

    async def _create_bot_impl(
        self,
        owner_user_id: str,
        *,
        username: str,
        display_name: str,
    ) -> JsonDict:
        await self._ensure_tables()

        username = username.strip().lower()
        if not BOT_USERNAME_RE.match(username):
            raise SynapseError(
                400,
                "username must be 3-32 chars: a-z, 0-9, underscore",
                Codes.INVALID_PARAM,
            )

        localpart = _bot_localpart(username)
        bot_user_id = f"@{localpart}:{self._server_name}"

        def _exists(txn: Any) -> str:
            txn.execute("SELECT 1 FROM setka_bots WHERE username = ?", (username,))
            if txn.fetchone():
                return "registered"
            txn.execute("SELECT 1 FROM users WHERE name = ?", (bot_user_id,))
            if txn.fetchone():
                return "orphan"
            return "new"

        exists_state = await self._store.db_pool.runInteraction("setka_bots_exists", _exists)
        if exists_state == "new" and await self._mas_user_exists(localpart):
            logger.info(
                "Setka create_bot: MAS user exists without Synapse row for %s",
                bot_user_id,
            )
            exists_state = "mas_only"

        if exists_state == "registered":
            raise SynapseError(409, "Bot username already taken", Codes.USER_IN_USE)
        if exists_state == "orphan":
            logger.info(
                "Setka create_bot: adopting orphan Matrix user %s for %s",
                bot_user_id,
                owner_user_id,
            )
            return await self._register_orphan_matrix_bot(
                owner_user_id,
                username=username,
                display_name=display_name,
            )

        matrix_password = secrets.token_urlsafe(32)
        label = display_name.strip() or username
        if exists_state == "mas_only":
            await self._mas_set_password_with_retry(localpart, matrix_password)
            await self._ensure_synapse_bot_user(
                localpart,
                bot_user_id,
                label,
                matrix_password,
            )
            try:
                await self._set_bot_display_name(bot_user_id, label)
            except Exception as e:
                logger.warning("Profile display name update failed for %s: %s", bot_user_id, e)
        else:
            await self._provision_bot_matrix_user(
                localpart,
                bot_user_id,
                label,
                matrix_password,
        )

        token = _new_token()
        bot_id = str(uuid.uuid4())
        now = self._clock.time_msec()

        def _insert(txn: Any) -> None:
            txn.execute(
                """
                INSERT INTO setka_bots (
                    bot_id, owner_user_id, bot_user_id, username, display_name,
                    token_hash, webhook_url, is_active, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, NULL, 1, ?, ?)
                """,
                (
                    bot_id,
                    owner_user_id,
                    bot_user_id,
                    username,
                    display_name.strip() or username,
                    _hash_token(token),
                    now,
                    now,
                ),
            )
            txn.execute(
                "INSERT INTO setka_bot_update_offsets (bot_id, next_update_id) VALUES (?, 1)",
                (bot_id,),
            )

        await self._store.db_pool.runInteraction("setka_bots_insert", _insert)
        await self._refresh_bot_user_cache()

        if username in ("botcreator", "bottool"):
            await self.set_commands(owner_user_id, bot_id, BOTCREATOR_DEFAULT_COMMANDS)

        return {
            "ok": True,
            "bot": {
                "bot_id": bot_id,
                "bot_user_id": bot_user_id,
                "username": username,
                "display_name": display_name.strip() or username,
            },
            "token": token,
            "matrix_user": localpart,
            "matrix_password": matrix_password,
            "bot_key": _format_bot_key(localpart, matrix_password, token),
        }

    async def _register_orphan_matrix_bot(
        self,
        owner_user_id: str,
        *,
        username: str,
        display_name: str,
    ) -> JsonDict:
        """Link an existing Matrix user (not yet in setka_bots) to a Setka bot owner."""
        await self._ensure_tables()
        username = _normalize_setka_username(username)
        localpart = _bot_localpart(username)
        bot_user_id = f"@{localpart}:{self._server_name}"
        label = display_name.strip() or username

        await self._ensure_synapse_bot_type(bot_user_id)

        token = _new_token()
        bot_id = str(uuid.uuid4())
        now = self._clock.time_msec()

        def _insert(txn: Any) -> None:
            txn.execute(
                """
                INSERT INTO setka_bots (
                    bot_id, owner_user_id, bot_user_id, username, display_name,
                    token_hash, webhook_url, is_active, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, NULL, 1, ?, ?)
                """,
                (
                    bot_id,
                    owner_user_id,
                    bot_user_id,
                    username,
                    label,
                    _hash_token(token),
                    now,
                    now,
                ),
            )
            txn.execute(
                "INSERT INTO setka_bot_update_offsets (bot_id, next_update_id) VALUES (?, 1)",
                (bot_id,),
            )

        await self._store.db_pool.runInteraction("setka_bots_adopt_insert", _insert)
        await self._refresh_bot_user_cache()

        if username in ("botcreator", "bottool"):
            await self.set_commands(owner_user_id, bot_id, BOTCREATOR_DEFAULT_COMMANDS)

        logger.info(
            "Setka bot adopted: %s for %s (owner %s)",
            bot_user_id,
            bot_id,
            owner_user_id,
        )
        return {
            "ok": True,
            "bot": {
                "bot_id": bot_id,
                "bot_user_id": bot_user_id,
                "username": username,
                "display_name": label,
            },
            "token": token,
            "matrix_user": localpart,
            "bot_key": f"{localpart}:<MAS_PASSWORD>:{token}",
            "setka_bot_key": f"{localpart}:<MAS_PASSWORD>:{token}",
            "note": "Подставьте пароль MAS в SETKA_BOT_KEY или выполните /newkey",
        }

    async def adopt_existing_bot(
        self,
        service_token: str | None,
        *,
        owner_user_id: str,
        username: str,
        display_name: str = "",
    ) -> JsonDict:
        """
        Service-only: register an **existing** Matrix user as a Setka bot (issue ``setka_`` token).

        Use when the MXID already exists (e.g. created via MAS) but is missing from ``setka_bots``.
        Does not change the MAS/Synapse password.
        """
        self._check_botcreator_service_token(service_token)
        await self._ensure_tables()

        username = _normalize_setka_username(username)
        if not BOT_USERNAME_RE.match(username):
            raise SynapseError(
                400,
                "username must be 3-32 chars: a-z, 0-9, underscore",
                Codes.INVALID_PARAM,
            )

        localpart = _bot_localpart(username)
        bot_user_id = f"@{localpart}:{self._server_name}"

        def _precheck(txn: Any) -> str | None:
            txn.execute(
                "SELECT 1 FROM setka_bots WHERE username = ? OR bot_user_id = ?",
                (username, bot_user_id),
            )
            if txn.fetchone():
                return "setka"
            txn.execute("SELECT 1 FROM users WHERE name = ?", (bot_user_id,))
            if not txn.fetchone():
                return "missing"
            return None

        pre = await self._store.db_pool.runInteraction("setka_bots_adopt_precheck", _precheck)
        if pre == "setka":
            raise SynapseError(
                409,
                "Bot already registered in setka_bots — use regenerate_token",
                Codes.USER_IN_USE,
            )
        if pre == "missing":
            raise SynapseError(
                404,
                f"Matrix user {bot_user_id} not found — create in MAS/Synapse first",
                Codes.NOT_FOUND,
            )

        return await self._register_orphan_matrix_bot(
            owner_user_id,
            username=username,
            display_name=display_name,
        )

    async def regenerate_matrix_password(self, owner_user_id: str, bot_id: str) -> JsonDict:
        await self._ensure_tables()
        password = secrets.token_urlsafe(32)

        def _txn(txn: Any) -> str | None:
            txn.execute(
                """
                SELECT bot_user_id FROM setka_bots
                WHERE bot_id = ? AND owner_user_id = ? AND is_active = 1
                """,
                (bot_id, owner_user_id),
            )
            row = txn.fetchone()
            return str(row[0]) if row else None

        bot_user_id = await self._store.db_pool.runInteraction(
            "setka_bots_get_user_for_password",
            _txn,
        )
        if not bot_user_id:
            raise SynapseError(404, "Bot not found", Codes.NOT_FOUND)

        try:
            await self._set_bot_matrix_password(bot_user_id, password, logout_devices=True)
        except SynapseError:
            raise
        except Exception as e:
            logger.exception("regenerate_matrix_password failed for %s", bot_user_id)
            raise SynapseError(503, f"Password reset failed: {e}", Codes.UNKNOWN) from e
        localpart = UserID.from_string(bot_user_id).localpart
        return {
            "ok": True,
            "matrix_user": localpart,
            "matrix_password": password,
            "bot_user_id": bot_user_id,
            "bot_key": f"{localpart}:{password}:<setka_токен>",
            "setka_bot_key": f"{localpart}:{password}:<setka_токен>",
        }

    async def reset_matrix_password_for_service(
        self,
        service_token: str | None,
        api_token: str,
    ) -> JsonDict:
        """Service-only: set Matrix login password for a bot (e.g. BotCreator bootstrap)."""
        self._check_botcreator_service_token(service_token)
        bot = await self._get_bot_by_token(api_token)
        password = secrets.token_urlsafe(32)
        try:
            await self._set_bot_matrix_password(bot["bot_user_id"], password)
        except SynapseError:
            raise
        except Exception as e:
            logger.exception("reset_matrix_password failed for %s", bot.get("bot_user_id"))
            raise SynapseError(500, f"Password reset failed: {e}", Codes.UNKNOWN) from e
        localpart = UserID.from_string(bot["bot_user_id"]).localpart
        return {
            "ok": True,
            "matrix_user": localpart,
            "matrix_password": password,
            "bot_user_id": bot["bot_user_id"],
        }

    async def update_bot(
        self,
        owner_user_id: str,
        bot_id: str,
        *,
        display_name: str | None = None,
        webhook_url: str | None = None,
        unset_webhook: bool = False,
    ) -> JsonDict:
        await self._ensure_tables()
        now = self._clock.time_msec()
        if webhook_url is not None and webhook_url and not webhook_url.startswith("https://"):
            raise SynapseError(400, "webhook url must use https", Codes.INVALID_PARAM)

        def _txn(txn: Any) -> JsonDict | None:
            txn.execute(
                """
                SELECT bot_user_id, username, display_name, webhook_url, created_at
                FROM setka_bots
                WHERE bot_id = ? AND owner_user_id = ? AND is_active = 1
                """,
                (bot_id, owner_user_id),
            )
            row = txn.fetchone()
            if not row:
                return None
            next_display_name = display_name.strip() if display_name else str(row[2])
            next_webhook = row[3]
            if unset_webhook:
                next_webhook = None
            elif webhook_url is not None:
                next_webhook = webhook_url or None
            txn.execute(
                """
                UPDATE setka_bots
                SET display_name = ?, webhook_url = ?, updated_at = ?
                WHERE bot_id = ? AND owner_user_id = ? AND is_active = 1
                """,
                (next_display_name, next_webhook, now, bot_id, owner_user_id),
            )
            return {
                "bot_id": bot_id,
                "bot_user_id": row[0],
                "username": row[1],
                "display_name": next_display_name,
                "webhook_url": next_webhook,
                "created_at": int(row[4]),
            }

        bot = await self._store.db_pool.runInteraction("setka_bots_update", _txn)
        if not bot:
            raise SynapseError(404, "Bot not found", Codes.NOT_FOUND)

        if display_name and display_name.strip():
            try:
                await self._set_bot_display_name(bot["bot_user_id"], display_name.strip())
            except Exception as e:
                logger.warning("Setka bot display name profile update failed: %s", e)

        return {"ok": True, "bot": bot}

    async def set_bot_avatar(
        self,
        owner_user_id: str,
        bot_id: str,
        avatar_url: str,
    ) -> JsonDict:
        await self._ensure_tables()
        await self._assert_bot_owner(owner_user_id, bot_id)

        def _txn(txn: Any) -> str | None:
            txn.execute(
                "SELECT bot_user_id FROM setka_bots WHERE bot_id = ? AND owner_user_id = ? AND is_active = 1",
                (bot_id, owner_user_id),
            )
            row = txn.fetchone()
            return str(row[0]) if row else None

        bot_user_id = await self._store.db_pool.runInteraction("setka_bots_avatar_user", _txn)
        if not bot_user_id:
            raise SynapseError(404, "Bot not found", Codes.NOT_FOUND)

        if not avatar_url.startswith(("mxc://", "https://")):
            raise SynapseError(400, "avatar_url must be mxc:// or https://", Codes.INVALID_PARAM)

        try:
            await self._set_bot_avatar_url(bot_user_id, avatar_url)
        except Exception as e:
            logger.exception("Setka bot avatar update failed for %s", bot_user_id)
            raise SynapseError(
                502,
                f"Could not set avatar: {e}",
                Codes.UNKNOWN,
            ) from e
        return {"ok": True, "bot_user_id": bot_user_id, "avatar_url": avatar_url}

    async def regenerate_token(self, owner_user_id: str, bot_id: str) -> JsonDict:
        await self._ensure_tables()
        token = _new_token()
        now = self._clock.time_msec()

        def _txn(txn: Any) -> bool:
            txn.execute(
                """
                UPDATE setka_bots
                SET token_hash = ?, updated_at = ?
                WHERE bot_id = ? AND owner_user_id = ? AND is_active = 1
                """,
                (_hash_token(token), now, bot_id, owner_user_id),
            )
            return txn.rowcount > 0

        if not await self._store.db_pool.runInteraction("setka_bots_regen_token", _txn):
            raise SynapseError(404, "Bot not found", Codes.NOT_FOUND)

        def _user(txn: Any) -> str | None:
            txn.execute(
                """
                SELECT bot_user_id FROM setka_bots
                WHERE bot_id = ? AND owner_user_id = ? AND is_active = 1
                """,
                (bot_id, owner_user_id),
            )
            row = txn.fetchone()
            return str(row[0]) if row else None

        bot_user_id = await self._store.db_pool.runInteraction("setka_bots_regen_user", _user)
        localpart = UserID.from_string(bot_user_id).localpart if bot_user_id else ""
        return {
            "ok": True,
            "token": token,
            "matrix_user": localpart,
            "bot_key": f"{localpart}:<MAS_PASSWORD>:{token}" if localpart else None,
            "setka_bot_key": f"{localpart}:<MAS_PASSWORD>:{token}" if localpart else None,
        }

    async def get_public_commands(self, bot_user_id: str) -> JsonDict:
        await self._ensure_tables()
        bot_id = await self._bot_id_for_user(bot_user_id)
        if not bot_id:
            return {"ok": True, "commands": []}

        def _txn(txn: Any) -> list[JsonDict]:
            txn.execute(
                "SELECT commands_json FROM setka_bot_meta WHERE bot_id = ?",
                (bot_id,),
            )
            row = txn.fetchone()
            if not row or not row[0]:
                return []
            try:
                data = json.loads(row[0])
            except json.JSONDecodeError:
                return []
            return data if isinstance(data, list) else []

        commands = await self._store.db_pool.runInteraction(
            "setka_bots_get_public_commands",
            _txn,
        )
        return {"ok": True, "commands": commands}

    async def get_commands(self, owner_user_id: str, bot_id: str) -> JsonDict:
        await self._ensure_tables()
        await self._assert_bot_owner(owner_user_id, bot_id)

        def _txn(txn: Any) -> list[JsonDict]:
            txn.execute(
                "SELECT commands_json FROM setka_bot_meta WHERE bot_id = ?",
                (bot_id,),
            )
            row = txn.fetchone()
            if not row or not row[0]:
                return []
            try:
                data = json.loads(row[0])
            except json.JSONDecodeError:
                return []
            return data if isinstance(data, list) else []

        commands = await self._store.db_pool.runInteraction("setka_bots_get_commands", _txn)
        return {"ok": True, "commands": commands}

    async def set_commands(
        self,
        owner_user_id: str,
        bot_id: str,
        commands: list[JsonDict],
    ) -> JsonDict:
        await self._ensure_tables()
        await self._assert_bot_owner(owner_user_id, bot_id)
        cleaned: list[JsonDict] = []
        for item in commands:
            if not isinstance(item, dict):
                continue
            command = str(item.get("command", "")).strip().lstrip("/")
            description = str(item.get("description", "")).strip()
            if not command:
                continue
            cleaned.append({"command": command, "description": description})

        payload = json.dumps(cleaned, separators=(",", ":"))

        def _txn(txn: Any) -> None:
            txn.execute(
                """
                INSERT INTO setka_bot_meta (bot_id, commands_json, default_reply_markup_json)
                VALUES (?, ?, NULL)
                ON CONFLICT(bot_id) DO UPDATE SET commands_json = excluded.commands_json
                """,
                (bot_id, payload),
            )

        await self._store.db_pool.runInteraction("setka_bots_set_commands", _txn)
        return {"ok": True, "commands": cleaned}

    async def get_reply_markup(self, owner_user_id: str, bot_id: str) -> JsonDict:
        await self._ensure_tables()
        await self._assert_bot_owner(owner_user_id, bot_id)

        def _txn(txn: Any) -> JsonDict | None:
            txn.execute(
                "SELECT default_reply_markup_json FROM setka_bot_meta WHERE bot_id = ?",
                (bot_id,),
            )
            row = txn.fetchone()
            if not row or not row[0]:
                return None
            try:
                data = json.loads(row[0])
            except json.JSONDecodeError:
                return None
            return data if isinstance(data, dict) else None

        markup = await self._store.db_pool.runInteraction("setka_bots_get_markup", _txn)
        return {"ok": True, "reply_markup": markup}

    async def set_reply_markup(
        self,
        owner_user_id: str,
        bot_id: str,
        reply_markup: JsonDict | None,
    ) -> JsonDict:
        await self._ensure_tables()
        await self._assert_bot_owner(owner_user_id, bot_id)
        payload = json.dumps(reply_markup, separators=(",", ":")) if reply_markup else None

        def _txn(txn: Any) -> None:
            txn.execute(
                """
                INSERT INTO setka_bot_meta (bot_id, commands_json, default_reply_markup_json)
                VALUES (?, NULL, ?)
                ON CONFLICT(bot_id) DO UPDATE SET default_reply_markup_json = excluded.default_reply_markup_json
                """,
                (bot_id, payload),
            )

        await self._store.db_pool.runInteraction("setka_bots_set_markup", _txn)
        return {"ok": True, "reply_markup": reply_markup}

    async def submit_callback_query(
        self,
        user_id: str,
        *,
        bot_user_id: str,
        event_id: str,
        callback_data: str,
    ) -> JsonDict:
        await self._ensure_tables()
        event = await self._store.get_event(event_id)
        users = await self._store.get_users_in_room(event.room_id)
        if user_id not in users:
            raise SynapseError(403, "Not in room", Codes.FORBIDDEN)

        bot_id = await self._bot_id_for_user(bot_user_id)
        if not bot_id:
            raise SynapseError(404, "Bot not found", Codes.NOT_FOUND)

        update = {
            "callback_query": {
                "id": str(uuid.uuid4()),
                "from": {"user_id": user_id},
                "chat_id": event.room_id,
                "message_id": event_id,
                "data": callback_data,
            }
        }
        update_id = await self._enqueue_update(bot_id, update)
        return {"ok": True, "update_id": update_id}

    async def submit_bot_message(
        self,
        user_id: str,
        *,
        bot_user_id: str,
        event_id: str,
        text: str | None = None,
        msgtype: str | None = None,
        url: str | None = None,
    ) -> JsonDict:
        """Enqueue plaintext from the client (works in E2EE rooms; like /setka/bot/callback)."""
        await self._ensure_tables()
        event_msgtype = str(msgtype or "m.text")
        body = str(text or "").strip()
        mxc_url = str(url or "").strip()
        if event_msgtype == "m.image":
            if not mxc_url.startswith("mxc://"):
                raise SynapseError(400, "url (mxc://…) is required for m.image", Codes.INVALID_PARAM)
        elif not body:
            raise SynapseError(400, "text is required", Codes.INVALID_PARAM)

        event = await self._store.get_event(event_id)
        if event.sender != user_id:
            raise SynapseError(403, "Not your message", Codes.FORBIDDEN)

        users = await self._store.get_users_in_room(event.room_id)
        if user_id not in users:
            raise SynapseError(403, "Not in room", Codes.FORBIDDEN)

        bot_id = await self._bot_id_for_user(bot_user_id)
        if not bot_id:
            raise SynapseError(404, "Bot not found", Codes.NOT_FOUND)

        in_room = bot_user_id in users
        if not in_room:
            try:
                in_room = await self._store.check_local_user_in_room(bot_user_id, event.room_id)
            except Exception:
                in_room = False
        if not in_room:
            raise SynapseError(403, "Bot not in room", Codes.FORBIDDEN)

        if event_msgtype == "m.image":
            text_for_bot = body or "[image]"
            update_message = {
                "message_id": event.event_id,
                "chat_id": event.room_id,
                "date": int(event.origin_server_ts),
                "from": {"user_id": user_id},
                "text": text_for_bot,
                "body": text_for_bot,
                "msgtype": "m.image",
                "url": mxc_url,
            }
        else:
            text_for_bot = _strip_bot_mention(body, bot_user_id)
            update_message = {
                "message_id": event.event_id,
                "chat_id": event.room_id,
                "date": int(event.origin_server_ts),
                "from": {"user_id": user_id},
                "text": text_for_bot,
                "body": text_for_bot,
                "msgtype": "m.text",
            }
            if text_for_bot != body:
                update_message["raw_text"] = body
        update_id = await self._enqueue_update(bot_id, {"message": update_message})
        if update_id:
            logger.info(
                "Setka bot %s queued client message update %s from %s (event %s)",
                bot_user_id,
                update_id,
                user_id,
                event_id,
            )
        return {"ok": True, "update_id": update_id}

    def _check_botcreator_service_token(self, token: str | None) -> None:
        if not self._botcreator_service_token:
            raise SynapseError(503, "BotCreator service is not configured", Codes.UNKNOWN)
        if not token or token != self._botcreator_service_token:
            raise SynapseError(401, "Invalid BotCreator service token", Codes.UNAUTHORIZED)

    async def dispatch_botcreator_action(
        self,
        service_token: str | None,
        *,
        owner_user_id: str,
        action: str,
        params: JsonDict,
    ) -> JsonDict:
        self._check_botcreator_service_token(service_token)
        action = action.lower().strip()
        if action == "list_bots":
            return await self.list_bots(owner_user_id)
        if action == "create_bot":
            return await self.create_bot(
                owner_user_id,
                username=str(params.get("username", "")),
                display_name=str(params.get("display_name", "")),
            )
        if action == "adopt_bot":
            return await self.adopt_existing_bot(
                service_token,
                owner_user_id=owner_user_id,
                username=str(params.get("username", "")),
                display_name=str(params.get("display_name", "")),
            )
        if action == "delete_bot":
            return await self.delete_bot(owner_user_id, str(params.get("bot_id", "")))
        if action == "update_bot":
            return await self.update_bot(
                owner_user_id,
                str(params.get("bot_id", "")),
                display_name=params.get("display_name"),
            )
        if action == "regenerate_token":
            return await self.regenerate_token(owner_user_id, str(params.get("bot_id", "")))
        if action == "regenerate_matrix_password":
            return await self.regenerate_matrix_password(
                owner_user_id,
                str(params.get("bot_id", "")),
            )
        if action == "set_avatar":
            return await self.set_bot_avatar(
                owner_user_id,
                str(params.get("bot_id", "")),
                str(params.get("avatar_url", "")),
            )
        if action == "reset_matrix_password":
            api_token = str(params.get("bot_token") or "")
            if not api_token:
                raise SynapseError(400, "bot_token is required", Codes.INVALID_PARAM)
            return await self.reset_matrix_password_for_service(service_token, api_token)
        if action == "set_webhook":
            return await self.set_webhook(
                owner_user_id,
                str(params.get("bot_id", "")),
                params.get("url"),
            )
        if action == "set_commands":
            commands = params.get("commands", [])
            if not isinstance(commands, list):
                raise SynapseError(400, "commands must be a list", Codes.INVALID_PARAM)
            return await self.set_commands(owner_user_id, str(params.get("bot_id", "")), commands)
        if action == "get_commands":
            return await self.get_commands(owner_user_id, str(params.get("bot_id", "")))
        if action == "set_reply_markup":
            markup = params.get("reply_markup")
            if markup is not None and not isinstance(markup, dict):
                raise SynapseError(400, "reply_markup must be an object", Codes.INVALID_PARAM)
            return await self.set_reply_markup(
                owner_user_id,
                str(params.get("bot_id", "")),
                markup,
            )
        raise SynapseError(400, f"Unknown action: {action}", Codes.INVALID_PARAM)

    async def _assert_bot_owner(self, owner_user_id: str, bot_id: str) -> None:
        def _txn(txn: Any) -> bool:
            txn.execute(
                """
                SELECT 1 FROM setka_bots
                WHERE bot_id = ? AND owner_user_id = ? AND is_active = 1
                """,
                (bot_id, owner_user_id),
            )
            return txn.fetchone() is not None

        if not await self._store.db_pool.runInteraction("setka_bots_assert_owner", _txn):
            raise SynapseError(404, "Bot not found", Codes.NOT_FOUND)

    async def delete_bot(self, owner_user_id: str, bot_id: str) -> JsonDict:
        await self._ensure_tables()
        now = self._clock.time_msec()

        def _txn(txn: Any) -> bool:
            txn.execute(
                """
                UPDATE setka_bots
                SET is_active = 0, updated_at = ?, webhook_url = NULL
                WHERE bot_id = ? AND owner_user_id = ? AND is_active = 1
                """,
                (now, bot_id, owner_user_id),
            )
            return txn.rowcount > 0

        if not await self._store.db_pool.runInteraction("setka_bots_deactivate", _txn):
            raise SynapseError(404, "Bot not found", Codes.NOT_FOUND)

        await self._refresh_bot_user_cache()
        return {"ok": True}

    async def set_webhook(self, owner_user_id: str, bot_id: str, url: str | None) -> JsonDict:
        await self._ensure_tables()
        now = self._clock.time_msec()
        if url is not None and not url.startswith("https://"):
            raise SynapseError(400, "webhook url must use https", Codes.INVALID_PARAM)

        def _txn(txn: Any) -> bool:
            txn.execute(
                """
                UPDATE setka_bots
                SET webhook_url = ?, updated_at = ?
                WHERE bot_id = ? AND owner_user_id = ? AND is_active = 1
                """,
                (url, now, bot_id, owner_user_id),
            )
            return txn.rowcount > 0

        if not await self._store.db_pool.runInteraction("setka_bots_webhook", _txn):
            raise SynapseError(404, "Bot not found", Codes.NOT_FOUND)

        return {"ok": True, "webhook_url": url}

    async def _get_bot_by_token(self, token: str) -> JsonDict:
        await self._ensure_tables()
        if not token.startswith(BOT_TOKEN_PREFIX):
            raise SynapseError(401, "Invalid bot token", Codes.UNAUTHORIZED)

        token_hash = _hash_token(token)

        def _txn(txn: Any) -> JsonDict | None:
            txn.execute(
                """
                SELECT bot_id, bot_user_id, username, display_name, webhook_url
                FROM setka_bots
                WHERE token_hash = ? AND is_active = 1
                """,
                (token_hash,),
            )
            row = txn.fetchone()
            if not row:
                return None
            return {
                "bot_id": row[0],
                "bot_user_id": row[1],
                "username": row[2],
                "display_name": row[3],
                "webhook_url": row[4],
            }

        bot = await self._store.db_pool.runInteraction("setka_bots_by_token", _txn)
        if not bot:
            raise SynapseError(401, "Invalid bot token", Codes.UNAUTHORIZED)
        return bot

    async def get_me(self, token: str) -> JsonDict:
        bot = await self._get_bot_by_token(token)

        def _txn(txn: Any) -> int:
            txn.execute(
                "SELECT next_update_id FROM setka_bot_update_offsets WHERE bot_id = ?",
                (bot["bot_id"],),
            )
            row = txn.fetchone()
            return int(row[0]) if row else 1

        def _meta(txn: Any) -> tuple[int, int]:
            txn.execute(
                "SELECT next_update_id FROM setka_bot_update_offsets WHERE bot_id = ?",
                (bot["bot_id"],),
            )
            row = txn.fetchone()
            next_id = int(row[0]) if row else 1
            # Rows with update_id >= next_id are impossible; count is total history size.
            txn.execute(
                "SELECT COUNT(*) FROM setka_bot_updates WHERE bot_id = ?",
                (bot["bot_id"],),
            )
            total = int(txn.fetchone()[0])
            return next_id, total

        next_update_id, pending_updates = await self._store.db_pool.runInteraction(
            "setka_bots_get_me_meta",
            _meta,
        )
        return {
            "ok": True,
            "result": {
                "id": bot["bot_id"],
                "username": bot["username"],
                "display_name": bot["display_name"],
                "bot_user_id": bot["bot_user_id"],
                "is_bot": True,
                "next_update_id": next_update_id,
                "pending_updates": pending_updates,
            },
        }

    async def accept_pending_invites_by_token(self, token: str) -> JsonDict:
        bot = await self._get_bot_by_token(token)
        result = await self.accept_pending_invites_for_user(bot["bot_user_id"])
        return {"ok": True, "result": result}

    async def accept_pending_invites_for_user(self, bot_user_id: str) -> JsonDict:
        await self._ensure_tables()
        if bot_user_id not in self._bot_user_ids:
            await self._refresh_bot_user_cache()
        if bot_user_id not in self._bot_user_ids:
            raise SynapseError(404, "Unknown Setka bot user", Codes.NOT_FOUND)

        invited = await self._store.get_invited_rooms_for_local_user(bot_user_id)
        joined: list[str] = []
        failed: list[str] = []
        for invite in invited:
            if await self._join_bot_to_room(bot_user_id, invite.room_id):
                joined.append(invite.room_id)
            else:
                failed.append(invite.room_id)

        if joined:
            logger.info(
                "Setka bot %s accepted %s pending invite(s): %s",
                bot_user_id,
                len(joined),
                joined,
            )
        return {"joined": joined, "failed": failed}

    async def send_message(
        self,
        token: str,
        *,
        chat_id: str,
        text: str,
        reply_markup: JsonDict | None = None,
    ) -> JsonDict:
        bot = await self._get_bot_by_token(token)
        room_id = chat_id
        body = text.strip()
        if not body:
            raise SynapseError(400, "text is required", Codes.INVALID_PARAM)

        users = await self._store.get_users_in_room(room_id)
        if bot["bot_user_id"] not in users:
            raise SynapseError(403, "Bot is not a member of this room", Codes.FORBIDDEN)

        content: JsonDict = {"msgtype": "m.text", "body": body}
        if reply_markup:
            content[SETKA_BOT_BUTTONS_KEY] = reply_markup

        requester = create_requester(bot["bot_user_id"])
        event_dict = {
            "type": EventTypes.Message,
            "room_id": room_id,
            "sender": bot["bot_user_id"],
            "content": content,
        }
        event, _ = await self._event_creation_handler.create_and_send_nonmember_event(
            requester,
            event_dict,
            ratelimit=False,
        )
        return {
            "ok": True,
            "result": {
                "message_id": event.event_id,
                "chat_id": room_id,
                "date": int(event.origin_server_ts),
            },
        }

    async def delete_message(
        self,
        token: str,
        *,
        chat_id: str,
        message_id: str,
    ) -> JsonDict:
        bot = await self._get_bot_by_token(token)
        room_id = chat_id
        users = await self._store.get_users_in_room(room_id)
        if bot["bot_user_id"] not in users:
            raise SynapseError(403, "Bot is not a member of this room", Codes.FORBIDDEN)

        requester = create_requester(bot["bot_user_id"])
        event_dict = {
            "type": EventTypes.Redaction,
            "room_id": room_id,
            "sender": bot["bot_user_id"],
            "content": {"reason": "Setka Bot API"},
            "redacts": message_id,
        }
        event, _ = await self._event_creation_handler.create_and_send_nonmember_event(
            requester,
            event_dict,
            ratelimit=False,
        )
        return {"ok": True, "result": {"message_id": event.event_id, "chat_id": room_id}}

    async def edit_message(
        self,
        token: str,
        *,
        chat_id: str,
        message_id: str,
        text: str,
    ) -> JsonDict:
        bot = await self._get_bot_by_token(token)
        room_id = chat_id
        body = text.strip()
        if not body:
            raise SynapseError(400, "text is required", Codes.INVALID_PARAM)

        users = await self._store.get_users_in_room(room_id)
        if bot["bot_user_id"] not in users:
            raise SynapseError(403, "Bot is not a member of this room", Codes.FORBIDDEN)

        content: JsonDict = {
            "msgtype": "m.text",
            "body": body,
            "m.new_content": {"msgtype": "m.text", "body": body},
            "m.relates_to": {
                "rel_type": "m.replace",
                "event_id": message_id,
            },
        }
        requester = create_requester(bot["bot_user_id"])
        event_dict = {
            "type": EventTypes.Message,
            "room_id": room_id,
            "sender": bot["bot_user_id"],
            "content": content,
        }
        event, _ = await self._event_creation_handler.create_and_send_nonmember_event(
            requester,
            event_dict,
            ratelimit=False,
        )
        return {
            "ok": True,
            "result": {
                "message_id": event.event_id,
                "chat_id": room_id,
                "date": int(event.origin_server_ts),
            },
        }

    async def get_updates(
        self,
        token: str,
        *,
        offset: int = 0,
        limit: int = 100,
    ) -> JsonDict:
        bot = await self._get_bot_by_token(token)
        limit = min(max(limit, 1), MAX_UPDATES_PER_POLL)

        def _txn(txn: Any) -> list[JsonDict]:
            txn.execute(
                """
                SELECT update_id, payload
                FROM setka_bot_updates
                WHERE bot_id = ? AND update_id > ?
                ORDER BY update_id ASC
                LIMIT ?
                """,
                (bot["bot_id"], offset, limit),
            )
            return [
                {"update_id": int(row[0]), "update": json.loads(row[1])}
                for row in txn.fetchall()
            ]

        updates = await self._store.db_pool.runInteraction("setka_bots_poll", _txn)
        return {"ok": True, "result": updates}

    async def set_webhook_by_token(self, token: str, url: str | None) -> JsonDict:
        bot = await self._get_bot_by_token(token)
        now = self._clock.time_msec()
        if url is not None and not url.startswith("https://"):
            raise SynapseError(400, "webhook url must use https", Codes.INVALID_PARAM)

        def _txn(txn: Any) -> bool:
            txn.execute(
                """
                UPDATE setka_bots
                SET webhook_url = ?, updated_at = ?
                WHERE bot_id = ? AND is_active = 1
                """,
                (url, now, bot["bot_id"]),
            )
            return txn.rowcount > 0

        if not await self._store.db_pool.runInteraction("setka_bots_webhook_token", _txn):
            raise SynapseError(404, "Bot not found", Codes.NOT_FOUND)

        return {"ok": True, "webhook_url": url}

    async def _get_owner_for_bot(self, bot_id: str) -> str:
        def _txn(txn: Any) -> str | None:
            txn.execute(
                "SELECT owner_user_id FROM setka_bots WHERE bot_id = ? AND is_active = 1",
                (bot_id,),
            )
            row = txn.fetchone()
            return str(row[0]) if row else None

        owner = await self._store.db_pool.runInteraction("setka_bots_owner", _txn)
        if not owner:
            raise SynapseError(404, "Bot not found", Codes.NOT_FOUND)
        return owner

    async def _enqueue_update(self, bot_id: str, update: JsonDict) -> int:
        now = self._clock.time_msec()
        payload = json.dumps(update, separators=(",", ":"))

        def _txn(txn: Any) -> tuple[int, str | None]:
            txn.execute(
                "SELECT next_update_id FROM setka_bot_update_offsets WHERE bot_id = ?",
                (bot_id,),
            )
            row = txn.fetchone()
            if not row:
                return 0, None
            update_id = int(row[0])
            txn.execute(
                """
                INSERT INTO setka_bot_updates (bot_id, update_id, payload, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (bot_id, update_id, payload, now),
            )
            txn.execute(
                "UPDATE setka_bot_update_offsets SET next_update_id = ? WHERE bot_id = ?",
                (update_id + 1, bot_id),
            )
            txn.execute(
                "SELECT webhook_url FROM setka_bots WHERE bot_id = ? AND is_active = 1",
                (bot_id,),
            )
            webhook_row = txn.fetchone()
            webhook_url = str(webhook_row[0]) if webhook_row and webhook_row[0] else None
            return update_id, webhook_url

        update_id, webhook_url = await self._store.db_pool.runInteraction(
            "setka_bots_enqueue",
            _txn,
        )
        if update_id:
            update["update_id"] = update_id
            if webhook_url:
                await self._deliver_webhook(
                    webhook_url,
                    {"update_id": update_id, "update": update},
                )
        return update_id

    async def _deliver_webhook(self, url: str, body: JsonDict) -> None:
        try:
            await self._http_client.request(
                "POST",
                url,
                data=json.dumps(body).encode("utf-8"),
                headers=Headers({b"Content-Type": [b"application/json"]}),
                timeout=WEBHOOK_TIMEOUT_SEC,
            )
        except Exception as e:
            logger.warning("Setka bot webhook delivery failed for %s: %s", url, e)

    async def _send_bot_room_message(
        self,
        bot_user_id: str,
        room_id: str,
        text: str,
        reply_markup: JsonDict | None = None,
    ) -> None:
        body = text.strip()
        if not body:
            return

        content: JsonDict = {"msgtype": "m.text", "body": body}
        if reply_markup:
            content[SETKA_BOT_BUTTONS_KEY] = reply_markup

        requester = create_requester(bot_user_id)
        event_dict = {
            "type": EventTypes.Message,
            "room_id": room_id,
            "sender": bot_user_id,
            "content": content,
        }
        await self._event_creation_handler.create_and_send_nonmember_event(
            requester,
            event_dict,
            ratelimit=False,
        )

    async def _leave_bot_from_room(self, bot_user_id: str, room_id: str) -> bool:
        try:
            requester = create_requester(bot_user_id, authenticated_entity=self._server_name)
            await self._room_member_handler.update_membership(
                requester=requester,
                target=UserID.from_string(bot_user_id),
                room_id=room_id,
                action=Membership.LEAVE,
                ratelimit=False,
            )
            logger.info("Setka bot %s left room %s", bot_user_id, room_id)
            return True
        except Exception as e:
            logger.warning(
                "Setka bot leave failed for %s in %s: %s",
                bot_user_id,
                room_id,
                e,
            )
            return False

    async def _join_bot_to_room(self, bot_user_id: str, room_id: str) -> bool:
        try:
            requester = create_requester(bot_user_id, authenticated_entity=self._server_name)
            await self._room_member_handler.update_membership(
                requester=requester,
                target=UserID.from_string(bot_user_id),
                room_id=room_id,
                action=Membership.JOIN,
                ratelimit=False,
            )
            logger.info("Setka bot %s joined room %s", bot_user_id, room_id)
        except Exception as e:
            logger.warning(
                "Setka bot join failed for %s in %s: %s",
                bot_user_id,
                room_id,
                e,
            )
            return False

        await self._maybe_send_botcreator_welcome(bot_user_id, room_id)
        return True

    async def _maybe_send_botcreator_welcome(self, bot_user_id: str, room_id: str) -> None:
        localpart = UserID.from_string(bot_user_id).localpart
        if localpart not in ("bottool_bot", "botcreator_bot", "botcreator"):
            return
            try:
                await self._send_bot_room_message(
                    bot_user_id,
                    room_id,
                    (
                        "Привет! Я BotCreator — помогу создать и настроить ботов Setka.\n"
                        "Напишите /help или /newbot"
                    ),
                    reply_markup={
                        "inline_keyboard": [
                        [{"text": "Создать бота", "callback_data": "/newbot"}],
                        [{"text": "Мои боты", "callback_data": "/mybots"}],
                        ]
                    },
                )
            except Exception as e:
                logger.warning("Setka botcreator welcome failed in %s: %s", room_id, e)

    async def _auto_leave_bot_on_user_leave(self, event: "EventBase") -> None:
        """When a human leaves a DM, the Setka bot leaves too (keeps chat tidy)."""
        leaver = event.state_key
        if not leaver or leaver in self._bot_user_ids:
            return
        room_id = event.room_id
        bots_in_room = await self._bots_in_room(room_id)
        if not bots_in_room:
            return
        try:
            joined = await self._store.get_users_in_room(room_id)
        except Exception:
            joined = []
        humans = [u for u in joined if u not in self._bot_user_ids]
        if humans:
            return
        service_localparts = frozenset({"bottool_bot", "botcreator_bot", "botcreator"})
        for bot_user_id in bots_in_room:
            localpart = UserID.from_string(bot_user_id).localpart
            if localpart in service_localparts:
                continue
            await self._leave_bot_from_room(bot_user_id, room_id)

    async def _auto_join_bot_invite(self, event: "EventBase") -> None:
        state_key = event.state_key
        if not state_key or state_key not in self._bot_user_ids:
            return
        await self._join_bot_to_room(state_key, event.room_id)

    @staticmethod
    def _message_body_from_content(content: dict[str, Any]) -> tuple[str, str, str | None] | None:
        msgtype = str(content.get("msgtype") or "m.text")
        if msgtype == "m.image":
            url = str(content.get("url") or "").strip()
            if not url.startswith("mxc://"):
                return None
            body = str(content.get("body") or "").strip() or "[image]"
            return msgtype, body, url
        if msgtype not in ("m.text", "m.notice"):
            return None
        body = str(content.get("body") or "").strip()
        if not body:
            return None
        return msgtype, body, None

    async def _bots_in_room(self, room_id: str) -> list[str]:
        if not self._bot_user_ids:
            await self._refresh_bot_user_cache()
        bot_ids_in_room: list[str] = []
        try:
            users_in_room = set(await self._store.get_users_in_room(room_id))
            bot_ids_in_room = [b for b in self._bot_user_ids if b in users_in_room]
        except Exception:
            pass
        if not bot_ids_in_room:
            for bot_user_id in self._bot_user_ids:
                try:
                    if await self._store.check_local_user_in_room(bot_user_id, room_id):
                        bot_ids_in_room.append(bot_user_id)
                except Exception:
                    continue
        return bot_ids_in_room

    async def _enqueue_room_message_event(self, event: "EventBase") -> None:
        if event.type != EventTypes.Message:
            return
        if event.sender in self._bot_user_ids:
            return
        content = event.content or {}
        if not isinstance(content, dict):
            return
        parsed = self._message_body_from_content(content)
        if not parsed:
            return
        msgtype, body, image_url = parsed

        bot_ids_in_room = await self._bots_in_room(event.room_id)
        if not bot_ids_in_room:
            return

        for bot_user_id in bot_ids_in_room:
            deliver, text_for_bot = await self._should_deliver_message_to_bot(
                room_id=event.room_id,
                bot_user_id=bot_user_id,
                body=body,
                content=content,
                bots_in_room=bot_ids_in_room,
                msgtype=msgtype,
            )
            if not deliver:
                continue
            if msgtype not in ("m.image",) and not text_for_bot:
                continue

        update_message = {
            "message_id": event.event_id,
            "chat_id": event.room_id,
            "date": int(event.origin_server_ts),
                "from": {"user_id": event.sender},
                "text": text_for_bot,
                "body": text_for_bot,
            "msgtype": msgtype,
        }
            if image_url:
                update_message["url"] = image_url
            if text_for_bot != body:
                update_message["raw_text"] = body

            bot_id = await self._bot_id_for_user(bot_user_id)
            if not bot_id:
                continue
            update_id = await self._enqueue_update(
                bot_id,
                {"message": update_message},
            )
            if update_id:
                logger.info(
                    "Setka bot %s queued %s update %s in %s from %s",
                    bot_user_id,
                    msgtype,
                    update_id,
                    event.room_id,
                    event.sender,
                )

    async def _check_event_for_spam_enqueue(
        self,
        event: "EventBase",
        room: str | None = None,
    ) -> bool | str:
        """Observe m.room.message (m.text) before persistence — backup for on_new_event."""
        if event.type != EventTypes.Message:
            return False
        run_as_background_process(
            "setka_bot_enqueue_mtext",
            self._hs.hostname,
            self._enqueue_room_message_event,
            event,
        )
        return False

    async def _reconcile_pending_invites(self) -> None:
        try:
            await self._ensure_tables()
            if not self._bot_user_ids:
                await self._refresh_bot_user_cache()
            for bot_user_id in list(self._bot_user_ids):
                await self.accept_pending_invites_for_user(bot_user_id)
        except Exception as e:
            logger.warning("Setka bots invite reconcile failed: %s", e)

    async def _on_new_event(
        self,
        event: "EventBase",
        state_events: dict | None = None,
    ) -> None:
        try:
            await self._ensure_tables()
        except Exception:
            return
        if not self._bot_user_ids:
            await self._refresh_bot_user_cache()
        if not self._bot_user_ids:
            return

        if event.type == EventTypes.Member and event.is_state():
            if (
                event.membership == Membership.INVITE
                and event.state_key in self._bot_user_ids
            ):
                logger.info(
                    "Setka bot invite detected: %s -> %s",
                    event.state_key,
                    event.room_id,
                )
                run_as_background_process(
                    "setka_bot_auto_join",
                    self._hs.hostname,
                    self._auto_join_bot_invite,
                    event,
                )
                return
            if (
                event.membership == Membership.LEAVE
                and event.state_key
                and event.state_key not in self._bot_user_ids
            ):
                run_as_background_process(
                    "setka_bot_auto_leave",
                    self._hs.hostname,
                    self._auto_leave_bot_on_user_leave,
                    event,
                )
                return

        if event.type == "m.room.encrypted":
            for bot_user_id in self._bot_user_ids:
                try:
                    if await self._store.check_local_user_in_room(bot_user_id, event.room_id):
                        logger.info(
                            "Setka bot %s: encrypted message in %s — Synapse cannot read body; "
                            "Web relays via POST /setka/bot/message, or bot uses Matrix /sync",
                            bot_user_id,
                            event.room_id,
                        )
                        break
                except Exception:
                    continue
            return

        if event.type != EventTypes.Message:
            return

        await self._enqueue_room_message_event(event)

    async def _bot_id_for_user(self, bot_user_id: str) -> str | None:
        def _txn(txn: Any) -> str | None:
            txn.execute(
                "SELECT bot_id FROM setka_bots WHERE bot_user_id = ? AND is_active = 1",
                (bot_user_id,),
            )
            row = txn.fetchone()
            return str(row[0]) if row else None

        return await self._store.db_pool.runInteraction("setka_bots_id_for_user", _txn)
