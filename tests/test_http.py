"""lib/http.py against a real local server: retries, Retry-After, the per-host breaker."""
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    import requests
    from lib import http
except ImportError:  # requests missing in a bare checkout; CI installs it
    http = None


class Handler(BaseHTTPRequestHandler):
    script = []  # status codes to return in order; "reset" drops the connection
    hits = 0
    retry_after = "0"
    extra = {}  # headers added to every response

    def do_GET(self):
        cls = type(self)
        step = cls.script[min(cls.hits, len(cls.script) - 1)]
        cls.hits += 1
        if step == "reset":
            self.connection.shutdown(socket.SHUT_RDWR)
            self.connection.close()
            return
        self.send_response(step)
        if step == 429:
            self.send_header("Retry-After", type(self).retry_after)
        for k, v in type(self).extra.items():
            if k != "Server":  # send_response already sent one, from version_string
                self.send_header(k, v)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def version_string(self):
        return type(self).extra.get("Server") or super().version_string()

    def log_message(self, *a):
        pass


@unittest.skipIf(http is None, "requests not installed")
class Resilience(unittest.TestCase):
    def setUp(self):
        Handler.hits = 0
        Handler.retry_after = "0"
        Handler.extra = {}
        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/x"
        http.reset_breakers()
        patcher = mock.patch.object(http, "BACKOFF", 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def test_reset_then_success_is_retried(self):
        Handler.script = ["reset", "reset", 200]
        self.assertEqual(http.get(self.url).status_code, 200)
        self.assertEqual(Handler.hits, 3)

    def test_5xx_and_429_are_retried(self):
        Handler.script = [503, 429, 200]
        self.assertEqual(http.session().get(self.url).status_code, 200)
        self.assertEqual(Handler.hits, 3)

    def test_a_cloudflare_429_or_503_is_not_retried(self):
        for headers, status in (({"cf-mitigated": "challenge"}, 429),
                                ({"cf-mitigated": "challenge"}, 503),
                                ({"Server": "cloudflare"}, 429)):
            Handler.hits, Handler.extra, Handler.script = 0, headers, [status, 200]
            http.reset_breakers()
            self.assertEqual(http.session().get(self.url).status_code, status)
            self.assertEqual(Handler.hits, 1)

    def test_an_origin_5xx_through_cloudflare_is_still_retried(self):
        Handler.extra, Handler.script = {"Server": "cloudflare"}, [503, 500, 200]
        self.assertEqual(http.session().get(self.url).status_code, 200)
        self.assertEqual(Handler.hits, 3)

    def test_404_is_not_retried(self):
        Handler.script = [404, 200]
        self.assertEqual(http.get(self.url).status_code, 404)
        self.assertEqual(Handler.hits, 1)

    def test_breaker_opens_after_repeated_exhausted_requests(self):
        Handler.script = ["reset"]
        for _ in range(http.BREAKER_FAILURES):
            with self.assertRaises(requests.ConnectionError):
                http.get(self.url)
        hits = Handler.hits
        with self.assertRaises(http.HostDown):
            http.get(self.url)
        self.assertEqual(Handler.hits, hits, "an open breaker must not touch the host")
        # HostDown is a ConnectionError, so every existing handler still catches it.
        self.assertTrue(issubclass(http.HostDown, requests.ConnectionError))

    def test_a_5xx_that_outlasts_the_retries_opens_the_breaker(self):
        Handler.script = [503]
        for _ in range(http.BREAKER_FAILURES):
            self.assertEqual(http.get(self.url).status_code, 503)
        self.assertTrue(http.host_is_down(self.url))

    def test_a_status_the_caller_does_not_retry_never_opens_the_breaker(self):
        # eTRAKiT's scanner: 500 is a permit number that does not exist yet.
        Handler.script = [500]
        s = http.session()
        retry = http.retry_policy()
        retry.status_forcelist = frozenset(http.RETRY_STATUSES) - {500}
        s.mount("http://", requests.adapters.HTTPAdapter(max_retries=retry))
        for _ in range(http.BREAKER_FAILURES + 1):
            self.assertEqual(s.get(self.url).status_code, 500)
        self.assertEqual(Handler.hits, http.BREAKER_FAILURES + 1)
        self.assertFalse(http.host_is_down(self.url))

    def test_retry_after_is_capped(self):
        Handler.script = [429, 200]
        Handler.retry_after = "99999"
        with mock.patch("urllib3.util.retry.time.sleep") as sleep:
            self.assertEqual(http.get(self.url).status_code, 200)
        self.assertEqual(max(c.args[0] for c in sleep.call_args_list), http.MAX_BACKOFF)

    def test_slow_failures_spend_the_host_budget(self):
        Handler.script = ["reset"]
        with mock.patch.object(http, "_clock", side_effect=[0, http.HOST_BUDGET]), \
                self.assertRaises(requests.ConnectionError):
            http.get(self.url)
        self.assertTrue(http.host_is_down(self.url))

    def test_a_read_timeout_is_retried_once(self):
        # A host that accepts and never answers: the caller's read timeout, twice, then done.
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(8)
        self.addCleanup(listener.close)
        url = f"http://127.0.0.1:{listener.getsockname()[1]}/"
        with self.assertRaises(requests.ConnectionError):
            http.get(url, timeout=(1, 0.3))
        attempts = 0
        listener.settimeout(0.1)
        try:
            while True:
                listener.accept()[0].close()
                attempts += 1
        except OSError:
            pass
        self.assertEqual(attempts, 1 + http.READ_TIMEOUT_RETRIES)

    def test_a_success_closes_the_breaker_count(self):
        Handler.script = ["reset"] * (http.RETRIES + 1) + [200]
        with self.assertRaises(requests.ConnectionError):
            http.get(self.url)
        self.assertEqual(http.get(self.url).status_code, 200)
        self.assertFalse(http.host_is_down(self.url))

    def test_default_timeout_is_applied(self):
        Handler.script = [200]
        with mock.patch.object(requests.Session, "request", return_value=mock.Mock(status_code=200)) as req:
            http.get(self.url)
        self.assertEqual(req.call_args.kwargs["timeout"], http.DEFAULT_TIMEOUT)


if __name__ == "__main__":
    unittest.main()
