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
            self.send_header("Retry-After", "0")
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *a):
        pass


@unittest.skipIf(http is None, "requests not installed")
class Resilience(unittest.TestCase):
    def setUp(self):
        Handler.hits = 0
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

    def test_a_returned_5xx_never_opens_the_breaker(self):
        Handler.script = [500]  # eTRAKiT's answer for a permit that does not exist yet
        for _ in range(http.BREAKER_FAILURES + 1):
            self.assertEqual(http.get(self.url).status_code, 500)
        self.assertFalse(http.host_is_down(self.url))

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
