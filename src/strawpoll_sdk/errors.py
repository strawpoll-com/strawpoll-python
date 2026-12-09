from __future__ import annotations

from typing import Any, Optional


class StrawPollError(Exception):
    """A request the API refused, or one that never reached it.

    ``status`` is the HTTP status (0 when the API could not be reached), ``code`` the
    machine-readable reason when the API gave one, like ``rate_limited``, ``daily_limit``,
    ``invalid_api_key`` or ``read_only_key``.
    """

    def __init__(
        self,
        message: str,
        *,
        status: int,
        code: Optional[str] = None,
        retry_after: Optional[float] = None,
        rate_limit: Optional[dict] = None,
        body: Any = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        #: Seconds to wait before trying again, after a 429.
        self.retry_after = retry_after
        self.rate_limit = rate_limit
        #: The error body as the API sent it.
        self.body = body

    def __repr__(self) -> str:
        return f"StrawPollError(status={self.status}, code={self.code!r}, message={self.message!r})"
