"""Setka Bot API exceptions."""


class SetkaBotError(RuntimeError):
    """Non-retryable API error."""


class TransientSetkaBotError(SetkaBotError):
    """Homeserver temporarily unavailable (502/503/504)."""
