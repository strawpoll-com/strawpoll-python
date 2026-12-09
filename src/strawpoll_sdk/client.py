from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Optional

from .errors import StrawPollError

VERSION = "0.1.0"
DEFAULT_BASE_URL = "https://strawpoll.com/api/v4"

_LINK = re.compile(r"^https?://[^/]+(?:/[a-z]{2})?/(?:r|forms|polls|embed)/([A-Za-z0-9_-]+)", re.IGNORECASE)


def poll_id(id_or_url: str) -> str:
    """A poll's id from its id or any of its links, like https://strawpoll.com/r/w8Jq3KdN/results."""
    text = str(id_or_url or "").strip()
    match = _LINK.match(text)
    return match.group(1) if match else text


def _quote(value: str) -> str:
    return urllib.parse.quote(poll_id(value), safe="")


def _number(headers: Any, name: str) -> Optional[float]:
    value = headers.get(name)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(number) if number.is_integer() else number


def _rate_limit(headers: Any) -> Dict[str, Optional[float]]:
    return {
        "limit": _number(headers, "x-ratelimit-limit"),
        "remaining": _number(headers, "x-ratelimit-remaining"),
        "reset": _number(headers, "x-ratelimit-reset"),
        "daily_limit": _number(headers, "x-ratelimit-daily-limit"),
        "daily_remaining": _number(headers, "x-ratelimit-daily-remaining"),
    }


def _dates(body: Dict[str, Any]) -> Dict[str, Any]:
    closes_at = body.get("closesAt")
    if isinstance(closes_at, datetime):
        if closes_at.tzinfo is None:
            closes_at = closes_at.replace(tzinfo=timezone.utc)
        body = {**body, "closesAt": closes_at.isoformat()}
    return body


def _drop_none(values: Dict[str, Any]) -> Dict[str, Any]:
    return {key: value for key, value in values.items() if value is not None}


class StrawPoll:
    """A client for the StrawPoll API (v4).

    >>> strawpoll = StrawPoll(api_key="...")
    >>> poll = strawpoll.polls.create(title="Lunch?", options=["Pizza", "Sushi"])
    >>> poll["urls"]["voteUrl"]

    The API key is read from ``STRAWPOLL_API_KEY`` when none is given. Responses are the API's
    JSON as dicts, with the API's own keys (``voteCount``, ``urls``…), as documented at
    https://strawpoll.com/docs/api.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        access_token: Optional[str] = None,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 30.0,
        max_retries: int = 2,
        user_agent: Optional[str] = None,
    ) -> None:
        if access_token:
            self._credentials = {"Authorization": f"Bearer {access_token}"}
        else:
            key = api_key or os.environ.get("STRAWPOLL_API_KEY")
            self._credentials = {"X-API-Key": key} if key else {}
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max(0, max_retries)
        self.user_agent = " ".join(filter(None, [f"strawpoll-sdk-python/{VERSION}", user_agent]))
        #: What the last response said about the rate limits.
        self.rate_limit: Optional[Dict[str, Optional[float]]] = None
        self.me = _Me(self)
        self.polls = _Polls(self)
        self.forms = _Forms(self)
        self.responses = _Responses(self)

    def request(
        self,
        method: str,
        path: str,
        *,
        query: Optional[Dict[str, Any]] = None,
        body: Any = None,
    ) -> Any:
        """Sends any request to the API, for endpoints this SDK has no method for."""
        url = f"{self.base_url}{path if path.startswith('/') else '/' + path}"
        params = {
            key: ("true" if value is True else "false" if value is False else value)
            for key, value in (query or {}).items()
            if value is not None
        }
        if params:
            url += "?" + urllib.parse.urlencode(params)
        headers = {"Accept": "application/json", "User-Agent": self.user_agent, **self._credentials}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"

        attempt = 0
        while True:
            request = urllib.request.Request(url, data=data, headers=headers, method=method)
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    self.rate_limit = _rate_limit(response.headers)
                    text = response.read().decode("utf-8")
                    return json.loads(text) if text else None
            except urllib.error.HTTPError as error:
                self.rate_limit = _rate_limit(error.headers)
                text = error.read().decode("utf-8", "replace")
                try:
                    payload = json.loads(text) if text else {}
                except ValueError:
                    payload = {"error": text}
                if not isinstance(payload, dict):
                    payload = {"error": str(payload)}
                retry_after = _number(error.headers, "retry-after")
                code = payload.get("code")
                retryable = (error.code == 429 and code != "daily_limit") or (
                    error.code >= 500 and method == "GET"
                )
                if retryable and attempt < self.max_retries:
                    time.sleep(retry_after if retry_after is not None else 2**attempt)
                    attempt += 1
                    continue
                raise StrawPollError(
                    payload.get("error") or f"The StrawPoll API answered {error.code}.",
                    status=error.code,
                    code=code,
                    retry_after=retry_after,
                    rate_limit=self.rate_limit,
                    body=payload,
                ) from None
            except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
                if method == "GET" and attempt < self.max_retries:
                    time.sleep(0.5 * 2**attempt)
                    attempt += 1
                    continue
                reason = getattr(error, "reason", error)
                raise StrawPollError(
                    f"The StrawPoll API could not be reached: {reason}", status=0
                ) from error

    def _every(self, list_page, page_size: int = 100) -> Iterator[dict]:
        offset = 0
        while True:
            page = list_page(limit=page_size, offset=offset)
            items: List[dict] = page.get("data") or []
            yield from items
            total = (page.get("pagination") or {}).get("total", 0)
            if len(items) < page_size or offset + len(items) >= total:
                return
            offset += page_size


class _Me:
    def __init__(self, client: StrawPoll) -> None:
        self._client = client

    def get(self) -> dict:
        """The account and the workspaces it belongs to."""
        return self._client.request("GET", "/me")


class _Polls:
    """Polls with one question: the quickest way to make one and read its results."""

    def __init__(self, client: StrawPoll) -> None:
        self._client = client

    def list(self, *, workspace_id: Optional[str] = None, limit: Optional[int] = None, offset: Optional[int] = None) -> dict:
        """A page of your polls, newest first: ``{"data": [...], "pagination": {...}}``."""
        query = _drop_none({"workspaceId": workspace_id, "limit": limit, "offset": offset})
        return self._client.request("GET", "/polls", query=query)

    def all(self, *, workspace_id: Optional[str] = None) -> Iterator[dict]:
        """Every poll, fetching pages as it goes."""
        return self._client._every(lambda **page: self.list(workspace_id=workspace_id, **page))

    def create(self, title: str, options: List[str], **settings: Any) -> dict:
        """Creates a poll; it is published at once unless ``status="draft"``.

        Settings take the API's names: ``type``, ``description``, ``allowMultiple``,
        ``allowOther``, ``requireNames``, ``resultsVisibility``, ``duplicateCheck``,
        ``closesAt`` (ISO text or a datetime), ``timezone``, ``workspaceId``, ``status``.
        """
        body = _dates({"title": title, "options": list(options), **settings})
        return self._client.request("POST", "/polls", body=body)

    def get(self, id: str) -> dict:
        """A poll with its options and results. Takes its id or any of its links."""
        return self._client.request("GET", f"/polls/{_quote(id)}")

    def update(self, id: str, **changes: Any) -> dict:
        """Changes what you send. ``options`` replaces the list; send ``{"id": ..., "label": ...}`` to keep an option's votes."""
        return self._client.request("PATCH", f"/polls/{_quote(id)}", body=_dates(changes))

    def close(self, id: str) -> dict:
        """Stops the poll from taking votes."""
        return self.update(id, isOpen=False)

    def reopen(self, id: str) -> dict:
        """Lets the poll take votes again."""
        return self.update(id, isOpen=True)

    def delete(self, id: str, *, permanent: bool = False) -> dict:
        """Moves the poll to the trash, or with ``permanent=True`` deletes it and its votes for good."""
        query = {"permanent": True} if permanent else None
        return self._client.request("DELETE", f"/polls/{_quote(id)}", query=query)


class _Forms:
    """Forms of every kind: surveys, quizzes, and polls with sections, fields and choices."""

    def __init__(self, client: StrawPoll) -> None:
        self._client = client

    def list(self, *, workspace_id: Optional[str] = None) -> List[dict]:
        """Every form you created, newest first, or every form of a workspace you belong to."""
        query = _drop_none({"workspaceId": workspace_id})
        return self._client.request("GET", "/forms", query=query)["data"]

    def create(self, form: Dict[str, Any]) -> dict:
        """Creates a form from sections; see the examples on https://strawpoll.com/docs/api."""
        return self._client.request("POST", "/forms", body=form)

    def get(self, slug: str) -> dict:
        return self._client.request("GET", f"/forms/{_quote(slug)}")

    def update(self, slug: str, changes: Dict[str, Any]) -> dict:
        """Changes the live form. A ``properties`` object you send replaces the saved one."""
        return self._client.request("PATCH", f"/forms/{_quote(slug)}", body=changes)

    def duplicate(self, slug: str) -> dict:
        return self._client.request("POST", f"/forms/{_quote(slug)}/duplicate")

    def publish(self, slug: str) -> dict:
        return self._client.request("POST", f"/forms/{_quote(slug)}/publish")

    def restore(self, slug: str) -> dict:
        return self._client.request("POST", f"/forms/{_quote(slug)}/restore")

    def delete(self, slug: str, *, permanent: bool = False) -> dict:
        query = {"permanent": True} if permanent else None
        return self._client.request("DELETE", f"/forms/{_quote(slug)}", query=query)


class _Responses:
    """The responses (votes) of a poll or form."""

    def __init__(self, client: StrawPoll) -> None:
        self._client = client

    def list(self, slug: str, *, limit: Optional[int] = None, offset: Optional[int] = None) -> dict:
        query = _drop_none({"limit": limit, "offset": offset})
        return self._client.request("GET", f"/forms/{_quote(slug)}/responses", query=query)

    def all(self, slug: str) -> Iterator[dict]:
        return self._client._every(lambda **page: self.list(slug, **page))
