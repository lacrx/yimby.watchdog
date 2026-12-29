"""Every request to a site outside this machine goes through here.

Why (2026-12-07): Oceanside's Legistar reset the connection on two nights running and the
scraper died on the first refused request, with no retry. Most scrapers built their own
`requests.Session()` or called `requests.get` bare, so each one had its own idea of a
timeout and almost none retried. One module, one policy:

- A connect failure, a dropped connection, a 429 or a 5xx is retried with backoff (0, 4,
  8 s); a read timeout is retried once, since a stalled host usually stays stalled and
  callers pass long read timeouts. A server's Retry-After is honoured up to MAX_BACKOFF, never longer.
- **A Cloudflare challenge or 429 is not retried** (2026-12-29). Each retry inside a
  Cloudflare block extends it; Laserfiche got 429s on three nights running this way. The
  caller gets the response at once, and it counts for the breaker. A 429 from a site not
  behind Cloudflare, and any plain 5xx, is still retried, honouring Retry-After.
- Every request has a timeout, even when the caller forgot one.
- **Circuit breaker.** A request fails for the breaker when it gets no response (refused,
  reset, timeout) or its retries are spent on a status the session retries. After
  BREAKER_FAILURES such requests in a row to one host, or HOST_BUDGET seconds spent on
  them, the next ones raise `HostDown` at once for the rest of the process. That bounds a
  dead host to about HOST_BUDGET plus one request, inside the pipeline's 30-minute phase
  limit. A host that refuses us should cost minutes, not the night, and it must fail loudly:
  `HostDown` is a `requests.ConnectionError`, so existing handlers and the phase's exit code
  see it the same way.

`get`, `post` and `session()` are drop-in replacements for `requests.get`, `requests.post`
and `requests.Session()`.
"""
import threading
import time
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.exceptions import MaxRetryError, ReadTimeoutError
from urllib3.util.retry import Retry

DEFAULT_TIMEOUT = (15, 60)  # connect, read
RETRIES = 3
READ_TIMEOUT_RETRIES = 1
BACKOFF = 2  # urllib3: no sleep before the first retry, then 4, 8 s
MAX_BACKOFF = 60
RETRY_STATUSES = (429, 500, 502, 503, 504)
BREAKER_FAILURES = 3
HOST_BUDGET = 600  # seconds of failed requests in a row before a host is given up
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) yimby-watchdog/1.0"


class HostDown(requests.ConnectionError):
    """The breaker for this host is open: earlier requests used up their retries."""


_clock = time.monotonic  # tests replace it
_lock = threading.Lock()
_failures = {}  # host -> (failed requests in a row, seconds they took)


def _host(url):
    return (urlsplit(str(url)).hostname or "").lower()


def host_is_down(url):
    with _lock:
        count, spent = _failures.get(_host(url), (0, 0.0))
        return count >= BREAKER_FAILURES or spent >= HOST_BUDGET


def reset_breakers():
    """For tests, and for a long-lived process that wants a host back."""
    with _lock:
        _failures.clear()


def _record(host, ok, seconds=0.0):
    with _lock:
        if ok:
            _failures.pop(host, None)
        else:
            count, spent = _failures.get(host, (0, 0.0))
            _failures[host] = (count + 1, spent + seconds)


def is_cloudflare_block(status, headers):
    """A challenge (cf-mitigated, on any status), or a 429 through Cloudflare. Every response
    from a Cloudflare-fronted site says Server: cloudflare, so a plain 503 from the city's own
    server still gets its retries."""
    if "cf-mitigated" in headers:
        return True
    return status == 429 and (headers.get("Server") or "").lower() == "cloudflare"


class _Retry(Retry):
    """urllib3 sleeps the raw Retry-After (an hour, if a server says so); cap it."""

    def get_retry_after(self, response):
        after = super().get_retry_after(response)
        return None if after is None else min(after, MAX_BACKOFF)

    def increment(self, method=None, url=None, response=None, error=None, _pool=None, _stacktrace=None):
        if response is not None and is_cloudflare_block(response.status, response.headers):
            raise MaxRetryError(_pool, url, f"Cloudflare {response.status}; not retried")
        # urllib3 counts a reset and a read timeout alike as `read`. A reset is cheap and often
        # passes; a timeout costs the caller's whole read timeout each time.
        if isinstance(error, ReadTimeoutError) and sum(
                isinstance(h.error, ReadTimeoutError) for h in self.history) >= READ_TIMEOUT_RETRIES:
            raise MaxRetryError(_pool, url, error) from error
        return super().increment(method, url, response, error, _pool, _stacktrace)


def retry_policy():
    return _Retry(
        total=RETRIES, connect=RETRIES, read=RETRIES, status=RETRIES,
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
        start = _clock()
        try:
            resp = super().request(method, url, *args, **kwargs)
        except (requests.ConnectionError, requests.Timeout):
            _record(host, ok=False, seconds=_clock() - start)
            raise
        # A status this session retries, still there after the retries, is a host that is not
        # serving. One it does not retry is the caller's to judge: eTRAKiT's scanner drops 500
        # from its list because 500 means a permit number that does not exist yet.
        retry = getattr(self.get_adapter(url), "max_retries", None)
        failed = resp.status_code in (getattr(retry, "status_forcelist", None) or ())
        _record(host, ok=not failed, seconds=_clock() - start)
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
