"""Every request to a site outside this machine goes through here.

Why (2026-12-07): Oceanside's Legistar reset the connection on two nights running and the
scraper died on the first refused request, with no retry. Most scrapers built their own
`requests.Session()` or called `requests.get` bare, so each one had its own idea of a
timeout and almost none retried. One module, one policy:

- A connect or read failure, a 429 or a 5xx is retried with backoff (0, 4, 8, 16 s), and a
  server's Retry-After is honoured, up to MAX_BACKOFF.
- Every request has a timeout, even when the caller forgot one.
- **Circuit breaker.** After BREAKER_FAILURES requests in a row to one host have failed to
  get any response (connection refused or reset, timeout, retries spent on 5xx), the next ones raise `HostDown` at once for the rest of the process. A host
  that refuses us should cost a minute, not the night, and it must still fail loudly:
  `HostDown` is a `requests.ConnectionError`, so existing handlers and the phase's exit code
  see it the same way.

`get`, `post` and `session()` are drop-in replacements for `requests.get`, `requests.post`
and `requests.Session()`.
"""
import threading
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

DEFAULT_TIMEOUT = (15, 60)  # connect, read
RETRIES = 4
BACKOFF = 2  # urllib3: no sleep before the first retry, then 4, 8, 16 s
MAX_BACKOFF = 120
RETRY_STATUSES = (429, 500, 502, 503, 504)
BREAKER_FAILURES = 3
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) yimby-watchdog/1.0"


class HostDown(requests.ConnectionError):
    """The breaker for this host is open: earlier requests used up their retries."""


_lock = threading.Lock()
_failures = {}  # host -> requests in a row that ended in a connection-level failure


def _host(url):
    return (urlsplit(str(url)).hostname or "").lower()


def host_is_down(url):
    with _lock:
        return _failures.get(_host(url), 0) >= BREAKER_FAILURES


def reset_breakers():
    """For tests, and for a long-lived process that wants a host back."""
    with _lock:
        _failures.clear()


def _record(host, ok):
    with _lock:
        if ok:
            _failures.pop(host, None)
        else:
            _failures[host] = _failures.get(host, 0) + 1


def retry_policy():
    return Retry(
        total=RETRIES, connect=RETRIES, read=RETRIES - 1, status=RETRIES,
        backoff_factor=BACKOFF, backoff_max=MAX_BACKOFF,
        status_forcelist=RETRY_STATUSES, allowed_methods=None,  # every call here is a read
        respect_retry_after_header=True,
        raise_on_status=False,  # the last response comes back; raise_for_status still works
    )


class Session(requests.Session):
    """A requests.Session with the retry policy mounted, a default timeout and the breaker."""

    def __init__(self, user_agent=USER_AGENT):
        super().__init__()
        adapter = HTTPAdapter(max_retries=retry_policy())
        self.mount("https://", adapter)
        self.mount("http://", adapter)
        if user_agent:
            self.headers["User-Agent"] = user_agent

    def request(self, method, url, *args, **kwargs):
        host = _host(url)
        if host_is_down(url):
            raise HostDown(f"{host}: {BREAKER_FAILURES} requests in a row failed after retries; "
                           "not trying it again in this run")
        kwargs.setdefault("timeout", DEFAULT_TIMEOUT)
        try:
            resp = super().request(method, url, *args, **kwargs)
        except (requests.ConnectionError, requests.Timeout):
            # RetryError (retries spent on 5xx) is a ConnectionError subclass too.
            _record(host, ok=False)
            raise
        # Any response means the host answers. A 5xx that comes back is the caller's to judge:
        # eTRAKiT answers 500 for a permit number that does not exist yet.
        _record(host, ok=True)
        return resp


def session(user_agent=USER_AGENT):
    return Session(user_agent)


# One session per call, as requests.get does, so no cookie leaks from one call to the next.
# The breaker is module state, so it still sees every call.
def get(url, **kwargs):
    with Session() as s:
        return s.get(url, **kwargs)


def post(url, data=None, json=None, **kwargs):
    with Session() as s:
        return s.post(url, data=data, json=json, **kwargs)


def head(url, **kwargs):
    with Session() as s:
        return s.head(url, **kwargs)
