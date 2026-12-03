"""Matrix Client-Server login with MAS refresh tokens."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any

import aiohttp

from setka_bot.exceptions import SetkaBotError
from setka_bot.state import load_matrix_device_id, save_matrix_device_id

logger = logging.getLogger("setka_bot.auth")

TOKEN_REFRESH_MARGIN_SEC = 30.0


class MatrixLoginError(SetkaBotError):
    """``m.login.password`` or token refresh failed."""


@dataclass
class MatrixSession:
    access_token: str
    user_id: str
    device_id: str | None = None
    refresh_token: str | None = None
    expires_at: float | None = None  # ``time.monotonic()`` deadline


def _localpart(user: str) -> str:
    return user.lstrip("@").split(":")[0]


def _session_from_login_response(data: dict[str, Any]) -> MatrixSession:
    token = str(data.get("access_token") or "")
    user_id = str(data.get("user_id") or "")
    if not token or not user_id:
        raise MatrixLoginError(f"login response missing token/user_id: {data}")
    expires_in_ms = data.get("expires_in_ms")
    expires_at: float | None = None
    if expires_in_ms is not None:
        try:
            expires_at = time.monotonic() + max(0.0, float(expires_in_ms) / 1000.0 - TOKEN_REFRESH_MARGIN_SEC)
        except (TypeError, ValueError):
            expires_at = None
    return MatrixSession(
        access_token=token,
        user_id=user_id,
        device_id=data.get("device_id"),
        refresh_token=data.get("refresh_token"),
        expires_at=expires_at,
    )


async def matrix_password_login(
    homeserver: str,
    user: str,
    password: str,
    *,
    session: aiohttp.ClientSession,
    device_name: str = "Setka Bot",
    device_id: str | None = None,
) -> MatrixSession:
    """
    ``m.login.password`` with ``refresh_token: true`` (MAS / MSC2918).

    ``user`` — localpart (`mybot_bot`) or full MXID.
    Password is the account password (MAS), not the short-lived access token.
    """
    body: dict[str, Any] = {
        "type": "m.login.password",
        "identifier": {"type": "m.id.user", "user": _localpart(user)},
        "password": password,
        "initial_device_display_name": device_name,
        "refresh_token": True,
    }
    if device_id:
        body["device_id"] = device_id
    url = f"{homeserver.rstrip('/')}/_matrix/client/v3/login"
    async with session.post(url, json=body, timeout=aiohttp.ClientTimeout(total=30)) as resp:
        data: dict[str, Any] = await resp.json()
        if resp.status >= 400:
            raise MatrixLoginError(f"login failed ({resp.status}): {data}")
        return _session_from_login_response(data)


async def matrix_refresh_access_token(
    homeserver: str,
    refresh_token: str,
    *,
    session: aiohttp.ClientSession,
) -> MatrixSession:
    """``POST /_matrix/client/v3/refresh`` — rotate MAS compatibility tokens."""
    url = f"{homeserver.rstrip('/')}/_matrix/client/v3/refresh"
    async with session.post(
        url,
        json={"refresh_token": refresh_token},
        timeout=aiohttp.ClientTimeout(total=30),
    ) as resp:
        data: dict[str, Any] = await resp.json()
        if resp.status >= 400:
            raise MatrixLoginError(f"refresh failed ({resp.status}): {data}")
        access_token = str(data.get("access_token") or "")
        if not access_token:
            raise MatrixLoginError(f"refresh response missing access_token: {data}")
        expires_in_ms = data.get("expires_in_ms")
        expires_at: float | None = None
        if expires_in_ms is not None:
            try:
                expires_at = time.monotonic() + max(0.0, float(expires_in_ms) / 1000.0 - TOKEN_REFRESH_MARGIN_SEC)
            except (TypeError, ValueError):
                expires_at = None
        new_refresh = data.get("refresh_token") or refresh_token
        return MatrixSession(
            access_token=access_token,
            user_id="",  # not returned by /refresh
            refresh_token=new_refresh,
            expires_at=expires_at,
        )


async def matrix_whoami(
    homeserver: str,
    access_token: str,
    *,
    session: aiohttp.ClientSession,
) -> str | None:
    info = await matrix_whoami_info(homeserver, access_token, session=session)
    return info.get("user_id") if info else None


async def matrix_whoami_info(
    homeserver: str,
    access_token: str,
    *,
    session: aiohttp.ClientSession,
) -> dict[str, str] | None:
    url = f"{homeserver.rstrip('/')}/_matrix/client/v3/account/whoami"
    headers = {"Authorization": f"Bearer {access_token}"}
    async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=15)) as resp:
        if resp.status >= 400:
            return None
        data = await resp.json()
        user_id = str(data.get("user_id") or "").strip()
        device_id = str(data.get("device_id") or "").strip()
        if not user_id:
            return None
        out = {"user_id": user_id}
        if device_id:
            out["device_id"] = device_id
        return out


class MatrixAuthManager:
    """
    Keeps a valid access token using MAS refresh tokens.

    Store **login + password** in env — not the access token (expires ~5 min on MAS).
    """

    def __init__(
        self,
        homeserver: str,
        user: str,
        password: str,
        *,
        session: aiohttp.ClientSession,
        device_name: str = "Setka Bot",
    ):
        self._homeserver = homeserver.rstrip("/")
        self._user = user
        self._password = password
        self._http = session
        self._device_name = device_name
        self._session: MatrixSession | None = None
        self._lock = asyncio.Lock()

    @property
    def user_id(self) -> str | None:
        return self._session.user_id if self._session else None

    @property
    def device_id(self) -> str | None:
        return self._session.device_id if self._session else None

    def _token_valid(self) -> bool:
        if not self._session or not self._session.access_token:
            return False
        if self._session.expires_at is None:
            return True
        return time.monotonic() < self._session.expires_at

    def _remember_device_id(self, device_id: str | None) -> None:
        value = str(device_id or "").strip()
        if not value:
            return
        if self._session:
            self._session.device_id = value
        save_matrix_device_id(value)

    async def _login(self) -> None:
        saved_device_id = load_matrix_device_id()
        self._session = await matrix_password_login(
            self._homeserver,
            self._user,
            self._password,
            session=self._http,
            device_name=self._device_name,
            device_id=saved_device_id,
        )
        if self._session.device_id:
            save_matrix_device_id(self._session.device_id)
        elif saved_device_id:
            self._remember_device_id(saved_device_id)
        logger.info(
            "Matrix login OK as %s (password + refresh, device=%s)",
            self._session.user_id,
            self._session.device_id or "?",
        )

    async def _refresh(self) -> None:
        if not self._session or not self._session.refresh_token:
            raise MatrixLoginError("no refresh token")
        refreshed = await matrix_refresh_access_token(
            self._homeserver,
            self._session.refresh_token,
            session=self._http,
        )
        user_id = self._session.user_id or refreshed.user_id
        self._session = MatrixSession(
            access_token=refreshed.access_token,
            user_id=user_id,
            device_id=self._session.device_id,
            refresh_token=refreshed.refresh_token,
            expires_at=refreshed.expires_at,
        )
        logger.debug("Matrix access token refreshed for %s", user_id)

    async def get_access_token(self) -> str:
        async with self._lock:
            if self._token_valid():
                return self._session.access_token  # type: ignore[union-attr]
            if self._session and self._session.refresh_token:
                try:
                    await self._refresh()
                    return self._session.access_token
                except MatrixLoginError as e:
                    logger.warning("Matrix refresh failed, re-login: %s", e)
            await self._login()
            return self._session.access_token  # type: ignore[union-attr]

    async def on_unauthorized(self) -> None:
        """Call after HTTP 401 / M_UNKNOWN_TOKEN — refresh or re-login."""
        async with self._lock:
            if self._session and self._session.refresh_token:
                try:
                    await self._refresh()
                    return
                except MatrixLoginError:
                    pass
            await self._login()
