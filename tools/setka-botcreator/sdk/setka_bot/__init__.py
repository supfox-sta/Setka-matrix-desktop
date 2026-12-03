"""Setka Matrix Bot API — Python client."""

from setka_bot.client import SetkaBotClient
from setka_bot.credentials import (
    SETKA_HOMESERVER,
    SetkaBotCredentials,
    format_bot_key,
    load_bot_key_from_env,
    parse_bot_key,
)
from setka_bot.exceptions import SetkaBotError, TransientSetkaBotError
from setka_bot.matrix_auth import (
    MatrixAuthManager,
    MatrixLoginError,
    MatrixSession,
    matrix_password_login,
    matrix_refresh_access_token,
    matrix_whoami,
)
from setka_bot.matrix_sync import SetkaBotMatrixSync, matrix_message_from_event

try:
    from setka_bot.matrix_sync_nio import SetkaBotMatrixSyncE2EE
except ImportError:
    SetkaBotMatrixSyncE2EE = None  # type: ignore[misc, assignment]

from setka_bot.runner import SetkaBot
from setka_bot.text import (
    extract_command_source,
    message_mentions_bot,
    normalize_group_command,
    parse_bot_command,
    prepare_incoming_text,
    strip_bot_mention,
    text_mentions_bot,
)

__version__ = "0.1.10"

__all__ = [
    "__version__",
    "SETKA_HOMESERVER",
    "MatrixAuthManager",
    "MatrixLoginError",
    "MatrixSession",
    "SetkaBot",
    "SetkaBotClient",
    "SetkaBotCredentials",
    "SetkaBotError",
    "SetkaBotMatrixSync",
    "SetkaBotMatrixSyncE2EE",
    "TransientSetkaBotError",
    "extract_command_source",
    "format_bot_key",
    "load_bot_key_from_env",
    "matrix_message_from_event",
    "matrix_password_login",
    "matrix_refresh_access_token",
    "matrix_whoami",
    "message_mentions_bot",
    "normalize_group_command",
    "parse_bot_key",
    "parse_bot_command",
    "prepare_incoming_text",
    "strip_bot_mention",
    "text_mentions_bot",
]
