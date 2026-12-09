import hashlib
import hmac
import json
import os
import threading
import time
import unittest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from strawpoll_sdk import StrawPoll, StrawPollError, parse_webhook, poll_id, verify_webhook

POLL = {"id": "w8Jq3KdN", "title": "Lunch?", "isOpen": True, "urls": {"voteUrl": "https://strawpoll.com/r/w8Jq3KdN"}}


class Stub:
    """A stand-in API: answers from routes, keeps every request."""

    def __init__(self, routes):
        self.seen = []
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def handle_one(self):
                url = urlparse(self.path)
                length = int(self.headers.get("content-length") or 0)
                raw = self.rfile.read(length).decode() if length else ""
                request = {
                    "method": self.command,
                    "path": url.path,
                    "query": {k: v[0] for k, v in parse_qs(url.query).items()},
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": json.loads(raw) if raw else None,
                }
                stub.seen.append(request)
                handler = routes.get(f"{self.command} {url.path}")
                status, body, headers = handler(request, stub.seen) if handler else (404, {"error": "Not found"}, {})
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PATCH = do_DELETE = do_PUT = handle_one

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}/api/v4"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class ClientTest(unittest.TestCase):
    def test_creates_a_poll_with_key_json_and_datetime(self):
        api = Stub({"POST /api/v4/polls": lambda r, s: (201, POLL, {"x-ratelimit-remaining": "119", "x-ratelimit-daily-remaining": "99"})})
        client = StrawPoll(api_key="sk_test", base_url=api.base, user_agent="tests/1")
        poll = client.polls.create("Lunch?", ["Pizza", "Sushi"], allowMultiple=True, closesAt=datetime(2026, 12, 24, 12, tzinfo=timezone.utc))
        self.assertEqual(poll["urls"]["voteUrl"], "https://strawpoll.com/r/w8Jq3KdN")
        request = api.seen[0]
        self.assertEqual(request["headers"]["x-api-key"], "sk_test")
        self.assertRegex(request["headers"]["user-agent"], r"^strawpoll-sdk-python/\d+\.\d+\.\d+ tests/1$")
        self.assertEqual(request["body"], {"title": "Lunch?", "options": ["Pizza", "Sushi"], "allowMultiple": True, "closesAt": "2026-12-24T12:00:00+00:00"})
        self.assertEqual(client.rate_limit["remaining"], 119)
        self.assertEqual(client.rate_limit["daily_remaining"], 99)
        api.close()

    def test_links_close_reopen_delete(self):
        api = Stub({
            "GET /api/v4/polls/w8Jq3KdN": lambda r, s: (200, POLL, {}),
            "PATCH /api/v4/polls/w8Jq3KdN": lambda r, s: (200, {**POLL, "isOpen": r["body"]["isOpen"]}, {}),
            "DELETE /api/v4/polls/w8Jq3KdN": lambda r, s: (200, {"success": True}, {}),
        })
        client = StrawPoll(access_token="tok", base_url=api.base)
        client.polls.get("https://strawpoll.com/r/w8Jq3KdN/results")
        self.assertFalse(client.polls.close("w8Jq3KdN")["isOpen"])
        self.assertTrue(client.polls.reopen("https://strawpoll.com/de/forms/w8Jq3KdN/edit")["isOpen"])
        client.polls.delete("w8Jq3KdN", permanent=True)
        self.assertEqual(api.seen[0]["headers"]["authorization"], "Bearer tok")
        self.assertNotIn("x-api-key", api.seen[0]["headers"])
        self.assertEqual([r["body"] for r in api.seen], [None, {"isOpen": False}, {"isOpen": True}, None])
        self.assertEqual(api.seen[3]["query"], {"permanent": "true"})
        api.close()

    def test_pages_through_every_poll(self):
        items = [{"id": f"p{i}"} for i in range(230)]

        def page(request, seen):
            limit, offset = int(request["query"]["limit"]), int(request["query"]["offset"])
            return 200, {"data": items[offset:offset + limit], "pagination": {"limit": limit, "offset": offset, "total": len(items)}}, {}

        api = Stub({"GET /api/v4/polls": page})
        client = StrawPoll(api_key="k", base_url=api.base)
        self.assertEqual(len(list(client.polls.all())), 230)
        self.assertEqual([r["query"]["offset"] for r in api.seen], ["0", "100", "200"])
        api.close()

    def test_retry_after_on_rate_limit_never_on_daily_limit(self):
        def me(request, seen):
            if len([r for r in seen if r["path"] == "/api/v4/me"]) == 1:
                return 429, {"error": "Slow down", "code": "rate_limited"}, {"retry-after": "1"}
            return 200, {"id": "u1"}, {}

        api = Stub({
            "GET /api/v4/me": me,
            "GET /api/v4/polls": lambda r, s: (429, {"error": "Used up", "code": "daily_limit"}, {"retry-after": "3600"}),
        })
        client = StrawPoll(api_key="k", base_url=api.base)
        started = time.time()
        self.assertEqual(client.me.get()["id"], "u1")
        self.assertGreaterEqual(time.time() - started, 0.9)
        with self.assertRaises(StrawPollError) as caught:
            client.polls.list()
        self.assertEqual((caught.exception.status, caught.exception.code, caught.exception.retry_after), (429, "daily_limit", 3600))
        self.assertEqual(len([r for r in api.seen if r["path"] == "/api/v4/polls"]), 1)
        api.close()

    def test_errors_carry_message_and_code(self):
        api = Stub({"POST /api/v4/polls": lambda r, s: (400, {"error": "A poll needs at least two options.", "code": "invalid"}, {})})
        client = StrawPoll(api_key="k", base_url=api.base, max_retries=0)
        with self.assertRaises(StrawPollError) as caught:
            client.polls.create("x", ["a"])
        self.assertEqual(str(caught.exception), "A poll needs at least two options.")
        self.assertEqual((caught.exception.status, caught.exception.code), (400, "invalid"))
        api.close()

    def test_unreachable_is_status_zero(self):
        client = StrawPoll(api_key="k", base_url="http://127.0.0.1:9/api/v4", max_retries=0, timeout=2)
        with self.assertRaises(StrawPollError) as caught:
            client.me.get()
        self.assertEqual(caught.exception.status, 0)

    def test_key_from_environment(self):
        api = Stub({"GET /api/v4/me": lambda r, s: (200, {"id": "u1"}, {})})
        os.environ["STRAWPOLL_API_KEY"] = "from-env"
        try:
            StrawPoll(base_url=api.base).me.get()
        finally:
            del os.environ["STRAWPOLL_API_KEY"]
        self.assertEqual(api.seen[0]["headers"]["x-api-key"], "from-env")
        api.close()

    def test_forms_list_is_one_list(self):
        api = Stub({"GET /api/v4/forms": lambda r, s: (200, {"data": [{"slug": "a"}, {"slug": "b"}]}, {})})
        self.assertEqual([f["slug"] for f in StrawPoll(api_key="k", base_url=api.base).forms.list()], ["a", "b"])
        api.close()

    def test_poll_id(self):
        self.assertEqual(poll_id("https://strawpoll.com/r/AbC123xY"), "AbC123xY")
        self.assertEqual(poll_id(" AbC123xY "), "AbC123xY")
        self.assertEqual(poll_id("http://localhost:5173/de/r/AbC123xY?x=1"), "AbC123xY")


class WebhookTest(unittest.TestCase):
    def test_signatures(self):
        secret = "whsec_test"
        body = json.dumps({"id": "d1", "event": "response.created"})
        timestamp = "1796760000"
        signature = "sha256=" + hmac.new(secret.encode(), f"d1.{timestamp}.{body}".encode(), hashlib.sha256).hexdigest()
        headers = {"X-StrawPoll-Delivery": "d1", "X-StrawPoll-Timestamp": timestamp, "X-StrawPoll-Signature": signature}
        now = int(timestamp) + 10
        self.assertTrue(verify_webhook(secret, body, headers, now=now))
        self.assertTrue(verify_webhook(secret, body.encode(), headers, now=now))
        self.assertFalse(verify_webhook(secret, body + " ", headers, now=now))
        self.assertFalse(verify_webhook("other", body, headers, now=now))
        self.assertFalse(verify_webhook(secret, body, headers, now=now + 3600))
        self.assertTrue(verify_webhook(secret, body, headers, now=now + 3600, tolerance=0))
        self.assertEqual(parse_webhook(secret, body, headers, now=now)["event"], "response.created")
        with self.assertRaises(ValueError):
            parse_webhook(secret, body, {**headers, "X-StrawPoll-Signature": "sha256=00"}, now=now)


if __name__ == "__main__":
    unittest.main()
