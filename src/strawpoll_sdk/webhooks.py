"""Checking that a webhook delivery came from StrawPoll.

StrawPoll signs ``<delivery id>.<timestamp>.<raw body>`` with HMAC-SHA256 under the webhook's
secret and sends ``X-StrawPoll-Signature: sha256=<hex>``, with ``X-StrawPoll-Delivery`` and
``X-StrawPoll-Timestamp`` (Unix seconds). See https://strawpoll.com/help/webhooks.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any, Mapping, Optional, Union

Body = Union[str, bytes]


def _header(headers: Mapping[str, Any], name: str) -> str:
    for key, value in headers.items():
        if key.lower() == name:
            if isinstance(value, (list, tuple)):
                value = value[0] if value else ""
            return str(value or "")
    return ""


def verify_webhook(
    secret: str,
    raw_body: Body,
    headers: Mapping[str, Any],
    *,
    tolerance: int = 300,
    now: Optional[float] = None,
) -> bool:
    """Whether a delivery is StrawPoll's.

    Pass the body exactly as it arrived (``request.body`` in Django, ``request.get_data()`` in
    Flask, ``await request.body()`` in FastAPI): a body parsed and serialized again no longer
    matches its signature. Deliveries older than ``tolerance`` seconds are refused; 0 turns that
    check off.
    """
    delivery = _header(headers, "x-strawpoll-delivery")
    timestamp = _header(headers, "x-strawpoll-timestamp")
    signature = _header(headers, "x-strawpoll-signature")
    if not (secret and delivery and timestamp and signature):
        return False
    try:
        sent_at = int(timestamp)
    except ValueError:
        return False
    current = time.time() if now is None else now
    if tolerance > 0 and abs(current - sent_at) > tolerance:
        return False
    body = raw_body if isinstance(raw_body, bytes) else raw_body.encode("utf-8")
    message = f"{delivery}.{timestamp}.".encode("utf-8") + body
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature, expected)


def parse_webhook(
    secret: str,
    raw_body: Body,
    headers: Mapping[str, Any],
    *,
    tolerance: int = 300,
    now: Optional[float] = None,
) -> dict:
    """Verifies a delivery and returns its event; raises ValueError when the signature does not match."""
    if not verify_webhook(secret, raw_body, headers, tolerance=tolerance, now=now):
        raise ValueError("The webhook signature does not match.")
    return json.loads(raw_body)
