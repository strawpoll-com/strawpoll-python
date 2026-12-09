# StrawPoll SDK for Python

The official client for the [StrawPoll API](https://strawpoll.com/docs/api): create polls, read their results, list responses and check webhook signatures. No dependencies; Python 3.9+.

```sh
pip install strawpoll-sdk
```

## Quick start

Create an API key under [**Settings → API keys**](https://strawpoll.com/settings?tab=api).

```python
from strawpoll_sdk import StrawPoll

strawpoll = StrawPoll(api_key="...")  # or set STRAWPOLL_API_KEY

poll = strawpoll.polls.create("Where should we go for lunch?", ["Pizza", "Sushi", "Tacos"])
print(poll["urls"]["voteUrl"])

results = strawpoll.polls.get(poll["id"])
for option in results["options"]:
    print(option["label"], option["votes"])
```

Responses are the API's JSON as dicts, with the API's own keys (`voteCount`, `urls`…), as documented in the [API reference](https://strawpoll.com/docs/api). Settings take the API's names too. Anywhere a poll id goes, a poll link works too.

## Polls

```python
from datetime import datetime, timezone

strawpoll.polls.create(
    "Team dinner",
    ["2026-12-01", "2026-12-02 18:00-20:00"],
    type="meeting",
    timezone="Europe/Berlin",
)
strawpoll.polls.create(
    "Next offsite",
    ["Lisbon", "Prague", "Valencia"],
    type="ranked_choice",
    resultsVisibility="public_after_response",
    closesAt=datetime(2026, 12, 24, 12, tzinfo=timezone.utc),
)

strawpoll.polls.update(poll_id, title="Where should we go for dinner?")
strawpoll.polls.close(poll_id)
strawpoll.polls.reopen(poll_id)
strawpoll.polls.delete(poll_id)  # to the trash; permanent=True deletes it for good

page = strawpoll.polls.list(limit=20)
for poll in strawpoll.polls.all():
    print(poll["title"], poll["voteCount"])
```

`polls.update` replaces the option list when you send `options`. Send an option as `{"id": ..., "label": ...}` to keep its votes.

## Forms and responses

```python
forms = strawpoll.forms.list()
form = strawpoll.forms.get("w8Jq3KdN")
for response in strawpoll.responses.all("w8Jq3KdN"):
    print(response["fields"])
```

For an endpoint without its own method, call `strawpoll.request(method, path, query=..., body=...)`, for example `strawpoll.request("POST", "/forms/w8Jq3KdN/codes", body={"count": 50})`.

## Errors and rate limits

A refused request raises `StrawPollError` with `status`, `code` (like `invalid_api_key`, `read_only_key`, `rate_limited` or `daily_limit`), `message` and `body`. When the API can't be reached, `status` is `0`.

```python
from strawpoll_sdk import StrawPollError

try:
    strawpoll.polls.get("nope")
except StrawPollError as error:
    if error.status != 404:
        raise
```

A `429 rate_limited` is retried after the time given in `Retry-After`, and so is a failed `GET`, up to `max_retries` times (default 2). A `daily_limit` is not retried. `strawpoll.rate_limit` holds what the last response reported, including `daily_remaining`.

## Webhooks

Check that a delivery came from StrawPoll before you use it. Pass the raw body:

```python
from strawpoll_sdk import parse_webhook

# Flask
@app.post("/strawpoll")
def strawpoll_webhook():
    event = parse_webhook(os.environ["STRAWPOLL_WEBHOOK_SECRET"], request.get_data(), request.headers)
    if event["event"] == "response.created":
        print(event["response"]["answers"])
    return "", 204
```

`verify_webhook` returns `True` or `False` instead of raising. Deliveries more than 5 minutes old are refused; pass `tolerance=` in seconds to change that.

## Options

`StrawPoll(api_key=None, *, access_token=None, base_url="https://strawpoll.com/api/v4", timeout=30.0, max_retries=2, user_agent=None)`. `access_token` is an OAuth token, sent as `Authorization: Bearer`.

## License

MIT. The API itself is covered by the [StrawPoll terms](https://strawpoll.com/terms).
