#!/usr/bin/env python3
"""Shared utilities for civic monitoring scrapers."""

import base64
import hashlib
import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse

import yaml

from lib import http


def _resolve_bin(name):
    """Find a working binary, preferring /usr/bin when linuxbrew is broken."""
    system_path = Path(f"/usr/bin/{name}")
    if system_path.exists():
        try:
            subprocess.run([str(system_path), "--version"],
                           capture_output=True, timeout=5)
            return str(system_path)
        except Exception:
            pass
    return shutil.which(name) or name


PDFTOTEXT_BIN = _resolve_bin("pdftotext")
CURL_BIN = _resolve_bin("curl")


ENV_FILE = Path(__file__).parent / ".env"
if ENV_FILE.exists():
    for line in ENV_FILE.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip("\"'"))

def _is_test_run():
    """True when this process was started by unittest or pytest, or is a file in tests/."""
    spec = getattr(sys.modules.get("__main__"), "__spec__", None)
    if spec and spec.name.split(".")[0] in ("unittest", "pytest"):
        return True
    script = Path(sys.argv[0] if sys.argv else "")
    if script.name in ("pytest", "py.test"):
        return True
    tests_dir = Path(__file__).resolve().parent / "tests"
    return script.suffix == ".py" and tests_dir in script.resolve().parents


def _init_error_tracking():
    """Send errors to the factory's GlitchTip (github.com/lacrx/factory) when SENTRY_DSN is
    set, from .env or the environment. Every pipeline script imports this module, so this
    is the one place to start it. Never raises: error reporting must not stop a scrape.

    Scraped page text can land in an exception message, and the factory treats every event
    as untrusted. Locals are not sent, because a frame can hold a whole downloaded page.

    Off in test runs: .env holds the real DSN, and a mocked failure is not a production one.
    """
    dsn = os.environ.get("SENTRY_DSN", "").strip()
    if not dsn or _is_test_run():
        return False
    # The SDK prints a setup checklist hint to stderr on every start, once per cron run.
    os.environ.setdefault("SENTRY_AGENT_HINTS", "0")
    try:
        import sentry_sdk

        sentry_sdk.init(
            dsn=dsn,
            environment=os.environ.get("SENTRY_ENVIRONMENT", "production"),
            # The commit that ran, so GlitchTip can say a failure began or stopped with it.
            release=_release(),
            data_collection={"user_info": False, "http_bodies": [], "stack_frame_variables": False},
            traces_sample_rate=None,
            # Probing for every auto-enabling integration (boto3, requests, ...) took 1.4s per
            # process on 2026-11-29, and a pipeline run starts hundreds of short processes.
            # The core ones (excepthook, logging breadcrumbs, dedupe) are still on.
            auto_enabling_integrations=False,
            # A scrape that failed exits while GlitchTip may be down; wait at most 1s for it.
            shutdown_timeout=1,
        )
    except Exception as exc:
        # Once per process, on stderr, which cron mails into the pipeline log.
        print(f"civic_utils: error tracking not started: {exc}", file=sys.stderr)
        return False
    return True


def _release():
    """The checked-out commit, read from .git without spawning git. None if unreadable."""
    try:
        git = Path(__file__).resolve().parent / ".git"
        if git.is_file():  # a worktree: "gitdir: <path>"
            git = Path(git.read_text().split(":", 1)[1].strip())
        head = (git / "HEAD").read_text().strip()
        if not head.startswith("ref:"):
            return head[:12]
        ref = head.split(" ", 1)[1]
        common = git / "commondir"
        base = (git / common.read_text().strip()).resolve() if common.exists() else git
        for root in (git, base):
            if (root / ref).exists():
                return (root / ref).read_text().strip()[:12]
        packed = base / "packed-refs"
        for line in packed.read_text().splitlines() if packed.exists() else []:
            if line.endswith(" " + ref):
                return line[:12]
    except Exception:
        pass
    return None


ERROR_TRACKING = _init_error_tracking()

REPO_ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("WATCHDOG_DATA_DIR", str(REPO_ROOT / "data")))
AGENCIES_FILE = REPO_ROOT / "agencies.yaml"

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) yimby-watchdog/1.0"
BROWSER_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"

_agencies_cache = None


def load_agencies(enabled_only=True):
    """Load agency registry from agencies.yaml. Returns dict keyed by slug."""
    global _agencies_cache
    if _agencies_cache is None:
        with open(AGENCIES_FILE) as f:
            _agencies_cache = yaml.safe_load(f).get("agencies", {})
    if enabled_only:
        return {k: v for k, v in _agencies_cache.items() if v.get("enabled", True)}
    return dict(_agencies_cache)


def watching_since(slug):
    """The day the pipeline first ran against `slug`, as 'YYYY-MM-DD', or None.
    A meeting dated after it with no documents is a loss; one dated before it is
    backfill, which no gap report counts (Thomas, 2026-12-29)."""
    v = load_agencies(enabled_only=False).get(slug, {}).get("watching_since")
    return str(v)[:10] if v else None


def body_listed(body, entries):
    """True when `body` is one of `entries` (lower case): equal to an entry, or the
    entry followed by a space ("Youth Commission - March 1, 2023"). A leading
    "Amended" is ignored."""
    b = re.sub(r"^amended\s+", "", (body or "").strip().lower())
    return bool(b) and any(b == s or b.startswith(s + " ") for s in entries)


def unwatched(slug, body):
    """True when `body` is listed under the agency's skip_extract_bodies. Such a body's
    meetings are still listed each night, so the source stays fresh, but none of its
    documents, attachments or captions are downloaded (Thomas, 2026-12-24)."""
    cfg = load_agencies(enabled_only=False).get(slug) or {}
    skip = {b.lower() for b in cfg.get("skip_extract_bodies") or []}
    return bool(skip) and body_listed(body, skip)


def agency_data_dir(slug):
    """Return data directory for an agency: data/{slug}/"""
    return DATA_DIR / slug


def agency_docs_dir(slug):
    """Return documents directory for an agency: data/{slug}/documents/"""
    return DATA_DIR / slug / "documents"


def agency_meetings_dir(slug):
    """Return meetings directory for an agency: data/{slug}/meetings/"""
    return DATA_DIR / slug / "meetings"


def permit_jsonl_files(slug, kind="permits"):
    """Return sorted JSONL permit/project files for an agency, any platform."""
    permits_dir = agency_data_dir(slug) / "permits"
    if not permits_dir.exists():
        return []
    return sorted(permits_dir.glob(f"*-{kind}-*.jsonl"))


def all_docs_dirs(enabled_only=True):
    """Return list of existing document directories across all agencies."""
    dirs = []
    for slug in load_agencies(enabled_only=enabled_only):
        d = agency_docs_dir(slug)
        if d.exists():
            dirs.append(d)
    return dirs


def all_meetings_dirs(enabled_only=True):
    """Return list of existing meeting directories across all agencies."""
    dirs = []
    for slug in load_agencies(enabled_only=enabled_only):
        d = agency_meetings_dir(slug)
        if d.exists():
            dirs.append(d)
    return dirs


# eScribe sits behind a Cloudflare challenge that opens and closes platform-wide
# (successes arrive in clusters across agencies at the same time; once a run
# hits a 403, nothing after it in that run has ever succeeded). So: space
# requests out, and after a challenge stop asking every eScribe host for a
# cooldown shared across processes. A blocked run then costs one request
# instead of dozens, and escribe-sweep retries a few times a day to catch the
# open windows.
ESCRIBE_HOST = "escribemeetings.com"
ESCRIBE_MIN_INTERVAL = float(os.environ.get("ESCRIBE_MIN_INTERVAL", "6"))
ESCRIBE_COOLDOWN_MIN = float(os.environ.get("ESCRIBE_COOLDOWN_MIN", "90"))
_escribe_last_request = 0.0
_escribe_notices = set()
_cf_session = None  # lazy-init CloudflareSession for browser bypass
_cf_cookies = {}    # domain -> {name: value} from last successful bypass
_cf_busy_until = 0.0     # epoch; bypass skipped until then after BrowserBusy
_cf_bypass_dead = False  # set only by process-wide causes (no playwright)
_cf_dead_domains = set()  # domains that gave up after CF_DOMAIN_FAIL_LIMIT failures
_cf_fail_counts = {}      # domain -> consecutive bypass failures this run
# One unreachable document used to disable the bypass for every remaining
# document and agency in the run. Tiers 1-3 work, so a single failure is far
# more likely to be a bad document than a systemic block: give each domain a
# few tries and keep the other domains working.
CF_DOMAIN_FAIL_LIMIT = int(os.environ.get("CF_DOMAIN_FAIL_LIMIT", "3"))
_CF_CHALLENGE_STATUSES = (403, 429, 503)
RECHECK_DAYS = 90        # re-visit window for meetings with no extracted docs


def _escribe_state_file():
    return DATA_DIR / ".escribe-blocked-until"


def escribe_blocked_until():
    """Epoch seconds until which eScribe downloads are paused, or 0."""
    try:
        until = float(_escribe_state_file().read_text().strip())
    except (OSError, ValueError):
        return 0.0
    return until if until > time.time() else 0.0


def _escribe_mark_blocked():
    until = time.time() + ESCRIBE_COOLDOWN_MIN * 60
    try:
        _escribe_state_file().write_text(str(until))
    except OSError:
        pass
    return until


def _escribe_notice(key, msg):
    if key not in _escribe_notices:
        _escribe_notices.add(key)
        print(msg, flush=True)


def _escribe_pace():
    global _escribe_last_request
    wait = _escribe_last_request + ESCRIBE_MIN_INTERVAL - time.time()
    if wait > 0:
        time.sleep(wait)
    _escribe_last_request = time.time()


def _is_pdf_bytes(data):
    return bool(data) and b"%PDF" in data[:1024]


def _is_pdf_file(path):
    try:
        with open(path, "rb") as f:
            return b"%PDF" in f.read(1024)
    except OSError:
        return False


def docx_text(data):
    """Plain text from .docx bytes, standard library only. None if it is not one."""
    try:
        xml = zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml")
    except Exception:
        return None
    text = re.sub(r"<[^>]+>", " ", xml.decode("utf-8", "replace"))
    return re.sub(r"\s+", " ", text).strip()


def _save_docx(content, dest_path):
    """Keep a .docx served where a PDF was expected, and its text as the .txt.

    Del Mar posts meeting-cancellation notices as .docx. Before 2026-11-28 each one
    was logged as a failed download twice a day for as long as the meeting stayed
    in the recheck window. Its text is what downstream reads anyway (doc index,
    triage, extraction all work from the .txt), so the document is now kept
    rather than failed. The original bytes sit beside it as .docx, which is also
    what marks it as fetched. Returns False if the bytes are not a readable .docx.
    """
    text = docx_text(content)
    if not text:
        return False
    docx_path = dest_path.with_suffix(".docx")
    part = docx_path.with_name(docx_path.name + ".part")
    part.write_bytes(content)
    os.replace(part, docx_path)
    dest_path.with_suffix(".txt").write_text(text + "\n")
    return True


def _save_pdf(content, dest_path):
    """Write content to dest_path only if it is a PDF (atomic via .part)."""
    if not _is_pdf_bytes(content):
        return False
    part = dest_path.with_name(dest_path.name + ".part")
    part.write_bytes(content)
    os.replace(part, dest_path)
    return True


def _clear_escribe_cooldown():
    try:
        _escribe_state_file().unlink(missing_ok=True)
    except OSError:
        pass


def _disable_bypass(domain=None):
    """Record a bypass failure. domain=None means a process-wide cause."""
    global _cf_bypass_dead
    if domain is None:
        _cf_bypass_dead = True
        _escribe_notice("bypass-dead", "  cf_bypass: disabled for the rest of this run")
        return
    n = _cf_fail_counts.get(domain, 0) + 1
    _cf_fail_counts[domain] = n
    if n >= CF_DOMAIN_FAIL_LIMIT:
        _cf_dead_domains.add(domain)
        _escribe_notice(f"bypass-dead-{domain}",
                        f"  cf_bypass: disabled for {domain} for the rest of this run "
                        f"({n} consecutive failures)")


def _bypass_fail(domain, reason, fatal=False):
    """Log a FAIL line and count it against the domain (or the whole run)."""
    print(f"cf_bypass: FAIL {domain}: {reason}", flush=True)
    _disable_bypass(None if fatal else domain)


def _bypass_ok(domain, tier):
    """A document came through: clear the cooldown and the domain's failure streak."""
    if ESCRIBE_HOST in domain:  # Laserfiche also uses the bypass; its success says nothing of eScribe
        _clear_escribe_cooldown()
    _cf_fail_counts.pop(domain, None)
    _cf_dead_domains.discard(domain)
    print(f"cf_bypass: OK {domain} ({tier})", flush=True)


def _try_browser_bypass(url, dest_path, direct=False):
    """Attempt PDF download via Playwright browser session.

    Solves the Cloudflare challenge once per domain, then reuses cookies.
    Returns True only if a validated PDF was saved. A domain is given up on
    after CF_DOMAIN_FAIL_LIMIT consecutive failures; a success resets its
    streak, and only a process-wide cause stops every domain at once.

    direct=True skips the cookie tiers and goes straight to the in-browser fetch,
    for a host where cookies never clear the challenge (Laserfiche): there the
    cookie tiers cost four extra challenged requests per document.
    """
    global _cf_session, _cf_cookies, _cf_busy_until
    domain = urlparse(url).netloc
    if _cf_bypass_dead or domain in _cf_dead_domains or time.time() < _cf_busy_until:
        return False
    try:
        from lib.cf_bypass import BrowserBusy, CloudflareSession
    except ImportError:
        _bypass_fail(domain, "playwright not importable", fatal=True)
        return False

    if _cf_session is None:
        _cf_session = CloudflareSession(headless=True)
        import atexit
        atexit.register(lambda: _cf_session.close() if _cf_session else None)

    def _fetch(cookies):
        """Returns (status, content, challenged); status None on network error."""
        ua = _cf_session.user_agent or BROWSER_UA  # cf_clearance is bound to the UA
        try:
            resp = http.get(url, timeout=60, cookies=cookies,
                                headers={"User-Agent": ua}, allow_redirects=True,
                                verify=False)
        except Exception:
            return None, None, False
        challenged = ("cf-mitigated" in resp.headers
                      or resp.status_code in _CF_CHALLENGE_STATUSES)
        return resp.status_code, resp.content, challenged

    # Step 1: try with cached cookies via requests
    if not direct and domain in _cf_cookies:
        status, content, challenged = _fetch(_cf_cookies[domain])
        if status == 200 and _save_pdf(content, dest_path):
            _bypass_ok(domain, "cached-cookies")
            return True
        if not challenged:
            # 404/410, 5xx, network error, non-PDF 200: cookies are fine, this doc is not
            print(f"  download: no PDF from cached cookies (status {status}) for {url}", flush=True)
            return False
        # Cached cf_clearance expired or was rejected: drop it and re-solve once
        _cf_cookies.pop(domain, None)
        _cf_session.invalidate(domain)

    if direct:
        try:
            data = _cf_session.download(url, dest_path)
        except BrowserBusy:
            _cf_busy_until = time.time() + 300
            return False
        except Exception as e:
            _bypass_fail(domain, f"browser download error: {e}")
            return False
        if _is_pdf_bytes(data) and dest_path.exists() and _is_pdf_file(dest_path):
            _bypass_ok(domain, "browser-direct")
            return True
        _bypass_fail(domain, "no PDF from browser download")
        return False

    # Step 2: solve challenge, get fresh cookies
    print(f"  cf_bypass: solving Cloudflare challenge for {domain}...", flush=True)
    try:
        cookies = _cf_session.get_request_cookies(url)
    except BrowserBusy:
        _cf_busy_until = time.time() + 300
        _escribe_notice("bypass-busy", f"cf_bypass: skipped {domain}: browser busy in another process (retry in 5 min)")
        return False
    except ImportError:
        _bypass_fail(domain, "playwright not importable", fatal=True)
        return False
    if not cookies:
        # solve() already logged its FAIL line; only a real challenge disables the bypass
        if getattr(_cf_session, "last_fail_challenge", True):
            _disable_bypass(domain)
        return False

    _cf_cookies[domain] = cookies
    status, content, challenged = _fetch(cookies)
    if status == 200 and _save_pdf(content, dest_path):
        _bypass_ok(domain, "fresh-cookies")
        return True
    if not challenged:
        # Challenge is cleared; this document is missing/broken. Not a bypass failure.
        print(f"  download: non-PDF response ({status}) for {url}", flush=True)
        return False

    # Step 3: direct browser download as last resort
    print(f"  cf_bypass: trying direct browser download...", flush=True)
    try:
        data = _cf_session.download(url, dest_path)
        if _is_pdf_bytes(data) and dest_path.exists() and _is_pdf_file(dest_path):
            _bypass_ok(domain, "browser-download")
            return True
    except BrowserBusy:
        _cf_busy_until = time.time() + 300
        return False
    except Exception as e:
        print(f"cf_bypass: FAIL {domain}: browser download error: {e}", flush=True)
        return False

    _bypass_fail(domain, "no PDF obtained via cookies or browser download")
    return False


def nofile_marker(dest_path):
    """Marker beside a download the source listed but served empty or as a non-document image."""
    return dest_path.with_name(dest_path.name + ".nofile")


def _image_type(resp):
    """The image type of a 200 response, read from its magic bytes, or None. The
    Content-Type alone is not trusted: an error or challenge page labelled image/*
    would otherwise be marked as a file the source never had."""
    if resp.status_code != 200:
        return None
    content = resp.content if isinstance(resp.content, bytes) else b""
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith(b"\x89PNG"):
        return "image/png"
    if content.startswith(b"GIF8"):
        return "image/gif"
    if content.startswith((b"II*\x00", b"MM\x00*")):
        return "image/tiff"
    return None


def _viewer_iframe_url(resp, url):
    """The src of a Granicus DocumentViewerInternalFrame iframe in an HTML wrapper, or None."""
    try:
        text = resp.content.decode("utf-8", "replace")
    except AttributeError:
        return None
    m = re.search(r'<iframe\b[^>]*\bNAME="DocumentViewerInternalFrame"[^>]*\bSRC="([^"]+)"',
                  text, re.I)
    if not m:
        return None
    inner = urljoin(url, html.unescape(m.group(1)))
    if urlparse(inner).netloc != urlparse(url).netloc:
        return None  # only follow a wrapper to its own host
    return inner


DEAD_LINK_RECHECK_DAYS = 90
# A few stale links on a hand-kept listing are normal; many in one run are a site move.
# Past this many 404/410 markers per host in one process, they are logged as failures.
DEAD_LINK_MAX_PER_RUN = 5
_dead_links = {}  # host -> markers written this process


BAD_BODY_RECHECK_DAYS = 14


def _dead_link_marker_expired(marker):
    """True for a 404/410 marker older than DEAD_LINK_RECHECK_DAYS, or a bad-body marker
    older than BAD_BODY_RECHECK_DAYS; empty-200 and image markers never expire."""
    try:
        data = json.loads(marker.read_text())
        if data.get("reason") == "bad-body":
            at = datetime.fromisoformat(data["at"])
            if at.tzinfo is None:
                at = at.astimezone()
            return (datetime.now().astimezone() - at).days >= BAD_BODY_RECHECK_DAYS
        if data.get("status") not in (404, 410):  # empty-200 markers carry no status
            return False
        at = datetime.fromisoformat(data["at"])
        if at.tzinfo is None:
            at = at.astimezone()  # a hand-edited or older marker
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return False
    return (datetime.now().astimezone() - at).days > DEAD_LINK_RECHECK_DAYS


def _dead_link_room(url):
    """Count a dead link for its host; False once the host passes DEAD_LINK_MAX_PER_RUN."""
    host = (urlparse(url).hostname or "").lower()
    _dead_links[host] = _dead_links.get(host, 0) + 1
    return _dead_links[host] <= DEAD_LINK_MAX_PER_RUN


def _is_broken_file(resp):
    """A 200 whose body is a file, just not a usable one. An HTML page is not marked: it
    can be a challenge, a login or an error page, and those must keep failing loudly."""
    body = (resp.content or b"").lstrip()[:512].lower()
    ctype = str(resp.headers.get("Content-Type", "") or "").lower()
    return (resp.status_code == 200 and bool(body) and "html" not in ctype
            and not body.startswith((b"<", b"{")))


def download_pdf(url, dest_path, headers=None, verify=True, dead_link_ok=False):
    """Download a PDF. Skips if already exists and valid.

    dead_link_ok: the caller scrapes a hand-kept listing, so a 404/410 means
    the listing is stale; remember it (.nofile marker) instead of logging a failure.

    For .pdf destinations an existing file must start with %PDF; otherwise
    (e.g. a saved challenge page) it is deleted and re-fetched.
    eScribe URLs are paced and attempt browser bypass on Cloudflare 403.
    """
    if dest_path.with_suffix(".docx").exists() and dest_path.with_suffix(".txt").exists():
        return True  # fetched before as a .docx; see _save_docx
    marker = nofile_marker(dest_path)
    if marker.exists():
        if _dead_link_marker_expired(marker):
            marker.unlink(missing_ok=True)
        else:
            return False  # the source served nothing for it before; see below
    if dest_path.exists() and dest_path.stat().st_size > 0:
        if dest_path.suffix.lower() != ".pdf" or _is_pdf_file(dest_path):
            return True
        print(f"  download: {dest_path.name} is not a PDF; discarding and re-fetching", flush=True)
        try:
            dest_path.unlink()
        except OSError:
            pass
    is_escribe = ESCRIBE_HOST in url
    if is_escribe:
        until = escribe_blocked_until()
        if until:
            # Try browser bypass instead of waiting for cooldown
            if _try_browser_bypass(url, dest_path):
                return True
            _escribe_notice("cooldown", f"  eScribe challenged; browser bypass failed; "
                                        f"downloads paused until {datetime.fromtimestamp(until):%H:%M}")
            return False
        _escribe_pace()
    hdrs = {"User-Agent": USER_AGENT}
    if headers:
        hdrs.update(headers)
    try:
        resp = http.get(url, timeout=60, headers=hdrs, allow_redirects=True,
                            verify=verify)
        resp.raise_for_status()
        if _save_pdf(resp.content, dest_path):
            return True
        if _save_docx(resp.content, dest_path):
            print(f"  download: kept a .docx as text for {url}", flush=True)
            return True
        inner = _viewer_iframe_url(resp, url)
        fetched = url
        if inner:
            fetched = inner
            # Granicus MetaViewer serves a wrapper page; the file is at the iframe src.
            # One hop only, so a wrapper pointing at itself cannot loop.
            resp = http.get(inner, timeout=60, headers=hdrs, allow_redirects=True,
                            verify=verify)
            resp.raise_for_status()
            if _save_pdf(resp.content, dest_path):
                return True
            if _save_docx(resp.content, dest_path):
                print(f"  download: kept a .docx as text for {url}", flush=True)
                return True
        if resp.status_code == 200 and not resp.content and not inner:
            # A listed file the source serves as an empty 200 has no file behind it:
            # 29 Oceanside records-site blobs from 2020-22 do (checked 2026-12-04;
            # every other blob downloads). Not a failure to page anyone about, and
            # not worth fetching again: the marker stops both.
            nofile_marker(dest_path).write_text(json.dumps(
                {"url": url, "at": datetime.now().astimezone().isoformat(timespec="seconds")}))
            print(f"  download: source has no file (empty 200) for {url}", flush=True)
            return False
        image = _image_type(resp)
        if image and not inner:
            # A photo posted as a document: the source serves it correctly, there is
            # no text to extract, and fetching it again changes nothing.
            nofile_marker(dest_path).write_text(json.dumps(
                {"url": url, "at": datetime.now().astimezone().isoformat(timespec="seconds"),
                 "reason": "image", "content_type": image}))
            print(f"  download: source file is an image, not a document ({image}) "
                  f"for {url}", flush=True)
            return False
        print(f"  download: non-PDF response ({resp.status_code}, "
              f"{resp.headers.get('Content-Type', '?')}) for {fetched}", flush=True)
        agency = _agency_from_path(dest_path)
        fixture = save_failure_fixture(agency, fetched, response=resp,
                                       request_headers=hdrs, phase="download")
        log_failure(agency, "download", url=fetched, status=resp.status_code,
                    msg="non-PDF response", fixture=fixture)
        if _is_broken_file(resp):
            # A broken file the source really serves (North Park's 2025-04-15 minutes:
            # 128 bytes of MacBinary header) failed every night. Log it, then ask again
            # every BAD_BODY_RECHECK_DAYS, so the alert repeats fortnightly, not daily.
            marker.write_text(json.dumps(
                {"url": url, "reason": "bad-body", "size": len(resp.content or b""),
                 "content_type": resp.headers.get("Content-Type"),
                 "head": (resp.content or b"")[:16].hex(),
                 "at": datetime.now().astimezone().isoformat(timespec="seconds")}))
        return False
    except Exception as e:
        status = getattr(getattr(e, "response", None), "status_code", None)
        if status == 403 and is_escribe:
            # Try browser bypass before giving up
            if _try_browser_bypass(url, dest_path):
                return True
            until = _escribe_mark_blocked()
            print(f"  eScribe Cloudflare challenge (403); browser bypass failed; "
                  f"pausing until {datetime.fromtimestamp(until):%H:%M}", flush=True)
        elif dead_link_ok and status in (404, 410) and _dead_link_room(url):
            nofile_marker(dest_path).write_text(json.dumps(
                {"url": url, "status": status,
                 "at": datetime.now().astimezone().isoformat(timespec="seconds")}))
            print(f"  download: source lists a missing file ({status}) for {url}", flush=True)
        else:
            # Not the eScribe 403 path, which has its own cooldown and sweep.
            # Capturing those too would fill the fixture directory with a
            # condition that is already handled.
            print(f"  download failed: {e}")
            agency = _agency_from_path(dest_path)
            fixture = save_failure_fixture(
                agency, url, response=getattr(e, "response", None), exc=e,
                request_headers=hdrs, phase="download",
            )
            log_failure(agency, "download", url=url, status=status,
                        exc_type=type(e).__name__, msg=str(e)[:300],
                        fixture=fixture)
        return False


def extract_text(pdf_path):
    """Extract text from PDF using pdftotext. Caches as .txt alongside."""
    txt_path = pdf_path.with_suffix(".txt")
    if txt_path.exists() and txt_path.stat().st_size > 0:
        return txt_path.read_text()
    try:
        result = subprocess.run(
            [PDFTOTEXT_BIN, "-layout", str(pdf_path), str(txt_path)],
            capture_output=True, text=True, timeout=60,
        )
        if result.returncode == 0 and txt_path.exists():
            return txt_path.read_text()
    except Exception as e:
        print(f"  pdftotext failed: {e}")
    return ""




def claude_api_call(client, max_retries=20, **kwargs):
    """Call Claude API with aggressive retry on rate limits.

    Retries with exponential backoff up to 10 minutes between attempts.
    Designed to survive token quota exhaustion — waits for refresh.
    """
    import anthropic

    for attempt in range(max_retries):
        try:
            return client.messages.create(**kwargs)
        except anthropic.RateLimitError as e:
            wait = min(60 * (2 ** attempt), 600)
            print(f"  Rate limited (attempt {attempt+1}/{max_retries}). Waiting {wait}s...")
            time.sleep(wait)
        except anthropic.APIStatusError as e:
            if e.status_code == 529:
                wait = min(30 * (2 ** attempt), 300)
                print(f"  API overloaded (attempt {attempt+1}/{max_retries}). Waiting {wait}s...")
                time.sleep(wait)
            else:
                raise
    raise Exception(f"API call failed after {max_retries} retries")


# Measured 2026-11-25: a bare `claude -p` loads the whole interactive Claude Code
# setup (system prompt, built-in and MCP tools, skills, user and project CLAUDE.md,
# auto memory, SessionStart hooks), about 44k tokens before the document arrives.
# These flags and variables cut a trivial call to about 600 tokens while keeping
# subscription auth. `--bare` would cut the same but never reads OAuth, so it
# would silently need ANTHROPIC_API_KEY and bill per token.
CLAUDE_P_SYSTEM = ("You are a careful assistant processing civic documents. "
                   "Answer only from the text you are given.")


def claude_p_command():
    """Return (argv, env) for a minimal `claude -p` billed to the subscription.

    No tools, MCP servers, skills, hooks, CLAUDE.md or memory; text output.
    ANTHROPIC_API_KEY is stripped so a stray key never turns batch work into
    per-token API spend.
    """
    cmd = ["claude", "-p", "--output-format", "text",
           "--system-prompt", CLAUDE_P_SYSTEM,
           "--tools", "",
           "--strict-mcp-config",
           "--disable-slash-commands",
           "--settings", '{"disableAllHooks": true}']
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    env["CLAUDE_CODE_DISABLE_CLAUDE_MDS"] = "1"
    env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
    return cmd, env


def claude_local_call(prompt, system=None, timeout=300):
    """Call Claude via claude -p (subscription, no API cost).

    Returns the response text, or None on failure.
    Mirrors claude_api_call() but for local/subscription use. `system` travels
    on stdin, not as --system-prompt: Linux caps one argv string at 128KB, and
    the analysis context this mirrors is about 260KB.
    """
    full_prompt = ""
    if system:
        full_prompt = f"SYSTEM CONTEXT:\n{system}\n\n---\n\n"
    full_prompt += prompt

    cmd, env = claude_p_command()
    try:
        result = subprocess.run(
            cmd,
            input=full_prompt,
            capture_output=True, text=True, timeout=timeout,
            env=env,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
        if result.stderr:
            print(f"  claude -p error: {result.stderr[:200]}")
        return None
    except FileNotFoundError:
        print("  claude CLI not found.")
        return None
    except subprocess.TimeoutExpired:
        print(f"  claude -p timed out ({timeout}s)")
        return None


def parse_escribe_date(start_field):
    """Parse /Date(milliseconds)/ format from eScribe API."""
    m = re.search(r"/Date\((\d+)\)/", start_field)
    if m:
        return datetime.fromtimestamp(int(m.group(1)) / 1000)
    return None


def safe_filename(name, max_len=80):
    """Clean a string for use in filenames."""
    name = re.sub(r'[^\w\s\-.]', '', name)
    name = re.sub(r'\s+', '_', name).strip('_')
    return name[:max_len] or "document"


def make_meeting_id(prefix, body, dt):
    """Generate slug-based meeting ID: {prefix}-{body_slug}-{YYYYMMDD}."""
    body_slug = re.sub(r'[^a-z0-9]+', '-', body.lower()).strip('-')[:30]
    date_part = dt.strftime('%Y%m%d') if isinstance(dt, datetime) else dt
    return f"{prefix}-{body_slug}-{date_part}"


def make_meeting_id_hash(prefix, body, date_str):
    """Generate hash-based meeting ID for platforms with non-unique body+date."""
    return hashlib.md5(f"{prefix}-{body}-{date_str}".encode()).hexdigest()[:12]


def meeting_needs_recheck(meeting_id, docs_dir, meeting_date_str, max_age_days=RECHECK_DAYS):
    """Return True if a meeting should be re-visited despite being in state.

    A meeting needs re-check when it has no extracted documents and its date
    is within max_age_days of today. This catches meetings first seen before
    their agenda was posted, and minutes posted weeks later.
    """
    docs_path = Path(docs_dir)
    if docs_path.exists():
        prefix = meeting_id + "-"
        for f in docs_path.iterdir():
            if f.name.startswith(prefix) and f.suffix == ".txt" and f.stat().st_size > 0:
                return False

    if not meeting_date_str:
        return False
    date_norm = normalize_date(meeting_date_str)
    if not date_norm:
        return False
    return recheck_due(Path(docs_dir).parent.name, date_norm, max_age_days)


WEEKLY_RECHECK_DAY = 6  # Sunday


def recheck_due(slug, date_norm, max_age_days=RECHECK_DAYS, now=None):
    """Is a meeting (YYYY-MM-DD) with no documents due another look tonight?

    Nightly within max_age_days. Older, but on or after the agency's watching_since,
    once a week on WEEKLY_RECHECK_DAY: after that date a missing document is a loss,
    and a download that failed once (Escondido's two closed sessions, 2026-07) was
    otherwise never tried again. Weekly, not nightly, because a meeting that truly
    has no documents would cost a request a night for good (Thomas, 2026-12-29)."""
    now = now or datetime.now()
    try:
        age = (now - datetime.strptime(date_norm, "%Y-%m-%d")).days
    except (TypeError, ValueError):
        return False
    if age <= max_age_days:
        return True
    since = watching_since(slug)
    return bool(since) and date_norm >= since and now.weekday() == WEEKLY_RECHECK_DAY


def cmd_list_meetings(slug):
    """Generic list command — prints all meetings for an agency."""
    meetings_dir = agency_meetings_dir(slug)
    if not meetings_dir.exists():
        print("No meetings directory found.")
        return

    meetings = []
    for mdir in sorted(meetings_dir.iterdir()):
        mf = mdir / "meeting.json"
        if mf.exists():
            meetings.append(load_json(mf))

    meetings.sort(key=lambda m: m.get("date", ""), reverse=True)
    for m in meetings:
        print(f"  {m.get('date', '?'):12s}  {m.get('body', '?'):40s}  {m.get('id', '?')}")
    print(f"\n  {len(meetings)} meetings total")


def load_json(path):
    """Load JSON file, return empty dict on failure."""
    try:
        return json.loads(Path(path).read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_json(path, data):
    """Save data as formatted JSON."""
    Path(path).write_text(json.dumps(data, indent=2, default=str))


def normalize_date(date_str):
    """Normalize date string to YYYY-MM-DD."""
    if not date_str:
        return ""
    if re.match(r"^\d{4}-\d{2}-\d{2}$", str(date_str)):
        return str(date_str)
    if re.match(r"^\d{4}-\d{2}$", str(date_str)):
        return str(date_str) + "-01"
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", str(date_str))
    if m:
        return f"{m.group(3)}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"
    return ""


def _match_meeting_id(filename, meeting_ids):
    """Find which meeting_id a document filename belongs to (longest prefix match).

    `meeting_ids` may be a set for speed: San Diego has ~50k documents and
    thousands of meetings, and a scan of every id per file is quadratic.
    """
    ids = meeting_ids if isinstance(meeting_ids, (set, frozenset, dict)) else set(meeting_ids)
    stem = filename[:-4] if filename.endswith(".txt") else None
    if stem in ids:
        return stem
    # Every '-' in the name is a place a meeting id could end; longest first.
    cuts = [i for i, ch in enumerate(filename) if ch == "-"]
    for i in reversed(cuts):
        if filename[:i] in ids:
            return filename[:i]
    return None


def _date_from_meeting_id(mid):
    """Extract YYYY-MM-DD from meeting IDs like cb-body-20260623 or ccc-2022-02.

    Tolerates the 'v{video_id}' suffix that marks the second and later meetings
    of one body on one day (e.g. cb-city-council-20261110v408378).
    """
    mid = re.sub(r"v\d+$", "", mid)
    m = re.search(r"(\d{4})(\d{2})(\d{2})$", mid)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.search(r"(\d{4}-\d{2})$", mid)
    if m:
        return m.group(1) + "-01"
    return ""


_TITLE_DATE_RE = re.compile(
    r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+(\d{1,2}),?\s+(\d{4})"
)
_TITLE_DATE_RE2 = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")


def _date_from_title(title):
    """Parse date from meeting title like 'City Council Meeting 6:00 p.m. - Jun 24, 2026'."""
    if not title:
        return ""
    m = _TITLE_DATE_RE.search(title)
    if m:
        months = {"Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
                  "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12}
        mon = months.get(m.group(1), 0)
        return f"{m.group(3)}-{mon:02d}-{int(m.group(2)):02d}"
    m = _TITLE_DATE_RE2.search(title)
    if m:
        return f"{m.group(3)}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"
    return ""


def _body_from_title(title):
    """Extract body name from title like 'Regular City Council Meeting 6:00 p.m. - Jun 24, 2026'."""
    if not title:
        return ""
    # Strip time and date suffix
    body = re.split(r"\s+\d{1,2}:\d{2}\s*[ap]\.?m\.?", title, flags=re.IGNORECASE)[0]
    # Strip prefixes like "Regular", "Special"
    body = re.sub(r"^(Regular|Special|Joint|Adjourned)\s+", "", body, flags=re.IGNORECASE)
    return body.strip(" -") or ""


def rebuild_doc_index(slug, state, docs_dir):
    """Build doc-index.json mapping document filenames to meeting dates.

    Called at end of each scraper's cmd_fetch(). Uses meeting_id prefix
    matching against on-disk .txt files.

    Date priority: extraction-derived date (from structured/*.json) is primary
    as meeting_date. Legistar/scraper date kept as filed_date for provenance.
    Falls back to filed_date when no extraction exists.
    """
    meetings = state.get("meetings", {})
    meeting_ids = set(meetings)
    documents = {}

    docs_path = Path(docs_dir)
    if not docs_path.exists():
        return 0

    structured_dir = DATA_DIR / "structured"
    extraction_dates = _load_extraction_dates(structured_dir)

    for txt_file in docs_path.glob("*.txt"):
        mid = _match_meeting_id(txt_file.name, meeting_ids)
        if mid and mid in meetings:
            m = meetings[mid]
            filed_date = normalize_date(m.get("date", ""))
            if not filed_date:
                filed_date = _date_from_title(m.get("title", ""))
            if not filed_date:
                filed_date = _date_from_meeting_id(mid)
            if not filed_date:
                continue

            stem = txt_file.name[:-4] if txt_file.name.endswith(".txt") else txt_file.name
            ext_date = extraction_dates.get(stem, "")

            entry = {
                "meeting_date": ext_date if ext_date else filed_date,
                "filed_date": filed_date,
                "body": m.get("body", "") or _body_from_title(m.get("title", "")),
            }
            documents[txt_file.name] = entry

    index = {
        "_generated": datetime.now().isoformat(timespec="seconds"),
        "documents": documents,
    }

    index_path = agency_data_dir(slug) / "doc-index.json"
    save_json(index_path, index)
    return len(documents)


def _load_extraction_dates(structured_dir):
    """Load date fields from extraction JSONs. Returns {stem: YYYY-MM-DD}."""
    dates = {}
    if not structured_dir.exists():
        return dates
    for json_file in structured_dir.glob("*.json"):
        if json_file.name in ("extraction-state.json", "meetings-state.json", "document-dates.json"):
            continue
        try:
            record = json.loads(json_file.read_text())
            if isinstance(record, dict) and "date" in record:
                d = record["date"]
                if d and re.match(r"^\d{4}-\d{2}-\d{2}$", str(d)):
                    dates[json_file.stem] = str(d)
        except (json.JSONDecodeError, Exception):
            continue
    return dates


DISCOVERY_LOG = DATA_DIR / "pipeline" / "discovery.jsonl"


def log_discovery(agency, meetings_found=0, meetings_new=0, docs_new=0, docs_unchanged=0):
    """Log scraper discovery stats for cost projection."""
    entry = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "agency": agency,
        "meetings_found": meetings_found,
        "meetings_new": meetings_new,
        "docs_new": docs_new,
        "docs_unchanged": docs_unchanged,
    }
    DISCOVERY_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(DISCOVERY_LOG, "a") as f:
        f.write(json.dumps(entry) + "\n")


# ─────────────────────────────────────────────────────────────────────────
# Failure records and fixtures
#
# discovery.jsonl records what a successful agency found. errors.jsonl is its
# sibling for what a failed one hit, so a run's outcome is readable without
# re-parsing pipeline-cron.log text. A fixture is the failing HTTP exchange
# saved to disk, which is what makes a failure replayable instead of merely
# reported.
# ─────────────────────────────────────────────────────────────────────────

ERRORS_LOG = DATA_DIR / "pipeline" / "errors.jsonl"
FAILURES_DIR = DATA_DIR / "pipeline" / "failures"
FIXTURE_BODY_LIMIT = 512 * 1024

# Both directions: a request header carries our credential, a response header
# carries the session the site just handed us. Fixtures sync to S3, and the
# bucket has versioning on, so a leaked cookie cannot be removed by overwriting
# the object.
REDACT_HEADERS = {
    "authorization", "proxy-authorization", "cookie", "set-cookie",
    "x-api-key", "x-auth-token", "x-csrf-token",
}


def _agency_from_path(path):
    """The agency slug from a data path, since download_pdf is handed a path, not a slug.

    data/<slug>/documents/x.pdf -> "<slug>". Returns "" when the path is not
    under DATA_DIR, which is the ad-hoc and test case.
    """
    try:
        rel = Path(path).resolve().relative_to(DATA_DIR.resolve())
    except Exception:
        return ""
    return rel.parts[0] if rel.parts else ""


def run_id():
    """This run's id. civic-pipeline exports it; an ad-hoc scraper run gets its own."""
    return os.environ.get("WATCHDOG_RUN_ID") or (
        "adhoc-" + datetime.now().strftime("%Y%m%dT%H%M%S")
    )


def _append_jsonl(path, entry):
    """Append one record as a single write().

    Agencies run as parallel subprocesses, and an O_APPEND write under PIPE_BUF
    is atomic on Linux while an interleaved one is not, so the record is built
    first and written once. Never raises: a logging bug must not be the thing
    that breaks a scrape.
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a") as f:
            f.write(json.dumps(entry, separators=(",", ":"), default=str) + "\n")
    except Exception:
        pass


def failure_entry(agency, phase, **fields):
    entry = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "run_id": run_id(),
        "event": "agency_failed",
        "agency": agency or "",
        "phase": phase or "",
    }
    entry.update({k: v for k, v in fields.items() if v not in (None, "")})
    return entry


def log_failure(agency, phase, detail=None, **fields):
    """Record one failure in errors.jsonl and send it to GlitchTip. Returns the entry written.

    `detail` (a log tail, a traceback) goes to GlitchTip only: errors.jsonl is read by the
    doctor every run and stays one short line per failure.
    """
    entry = failure_entry(agency, phase, **fields)
    _append_jsonl(ERRORS_LOG, entry)
    report_failure(entry, detail=detail)
    return entry


def failure_fingerprint(entry):
    """One GlitchTip issue per agency and phase. The message carries a URL or a status that
    changes every run, and grouping on it would file the same broken scraper many times."""
    return ["agency_failed", entry.get("agency") or "-", entry.get("phase") or "-"]


MAX_DETAIL_CHARS = 4000


def failure_title(entry):
    """`del_mar download failed: non-PDF response`, or `pipeline: Meeting merge failed (rc=1)`
    for a phase with no agency."""
    who = entry.get("agency") or "pipeline:"
    what = entry.get("msg") or entry.get("error") or entry.get("status") or ""
    if entry.get("timed_out"):
        tail = " (timed out)"
    elif what:
        tail = f": {str(what)[:200]}"
    elif entry.get("rc") not in (None, ""):
        tail = f" (rc={entry['rc']})"
    else:
        tail = ""
    return f"{who} {entry.get('phase') or '?'} failed{tail}"


def agency_hosts(slug):
    """Every outside host an agency's data comes from, from agencies.yaml: meetings, API,
    permits and permit mirrors. Sorted; empty for an unknown slug or no slug."""
    if not slug:
        return []
    # Called while reporting a failure: a malformed agencies.yaml must cost the tags, not the
    # report.
    try:
        cfg = load_agencies(enabled_only=False).get(slug) or {}
        permits = cfg.get("permits") or {}
        urls = [cfg.get("base_url"), cfg.get("api_base"), permits.get("base_url")]
        urls += [m.get("base_url") for m in permits.get("mirrors") or [] if isinstance(m, dict)]
        return sorted({urlparse(u).hostname for u in urls if isinstance(u, str) and urlparse(u).hostname})
    except Exception:
        return []


def blocking_tags(entry):
    """Tags that tell the factory this failure stops data we want from arriving.

    Any failure recorded against an agency is one: a meeting, document or permit of that
    agency did not come in. The factory escalates such an issue as gordian when it repeats
    on several days (factory/gordian.py), even after triage called it not-code, because a
    site that refuses us every night is not going to resolve itself.
    """
    if not entry.get("agency"):
        return {}
    tags = {"blocks": "data"}
    hosts = agency_hosts(entry["agency"])
    if hosts:
        tags["hosts"] = ",".join(hosts)[:200]
    return tags


def report_failure(entry, detail=None):
    """Send one failure to GlitchTip, without writing errors.jsonl. For a failure that has no
    place in the doctor's per-run file (an escribe-sweep between runs, an S3 sync)."""
    if not ERROR_TRACKING:
        return
    try:
        import sentry_sdk

        with sentry_sdk.new_scope() as scope:
            scope.fingerprint = failure_fingerprint(entry)
            for key, value in blocking_tags(entry).items():
                scope.set_tag(key, value)
            scope.set_tag("agency", entry.get("agency") or "-")
            scope.set_tag("phase", entry.get("phase") or "-")
            if entry.get("platform"):
                scope.set_tag("platform", entry["platform"])
            if entry.get("rc") not in (None, ""):
                scope.set_tag("rc", str(entry["rc"]))
            ctx = {k: str(v)[:500] for k, v in entry.items()}
            if detail:
                ctx["detail"] = str(detail)[-MAX_DETAIL_CHARS:]
            scope.set_context("failure", ctx)
            sentry_sdk.capture_message(failure_title(entry), level="error")
    except Exception:
        pass


_reported_exceptions = set()


def report_exception(exc, **tags):
    """Send an exception the code caught and survived. One event per exception type and
    raise site per process: a run that fails the same way on 200 documents is one event,
    and GlitchTip counts the repeats across runs. Never raises."""
    if not ERROR_TRACKING or not isinstance(exc, BaseException):
        return
    tb = exc.__traceback__
    while tb is not None and tb.tb_next is not None:
        tb = tb.tb_next
    site = (type(exc).__name__, tb.tb_frame.f_code.co_filename if tb else "", tb.tb_lineno if tb else 0)
    if site in _reported_exceptions:
        return
    _reported_exceptions.add(site)
    try:
        import sentry_sdk

        with sentry_sdk.new_scope() as scope:
            for k, v in tags.items():
                if v not in (None, ""):
                    scope.set_tag(k, str(v)[:200])
            scope.set_tag("run_id", run_id())
            sentry_sdk.capture_exception(exc)
    except Exception:
        pass


def _redact_headers(headers):
    """Header mapping with credentials replaced. Unknown header names pass through."""
    out = {}
    try:
        items = dict(headers or {}).items()
    except Exception:
        return out
    for key, value in items:
        out[str(key)] = (
            "[redacted]" if str(key).lower() in REDACT_HEADERS else str(value)
        )
    return out


def save_failure_fixture(agency, url, response=None, exc=None,
                         platform=None, method="GET", request_headers=None,
                         phase=None):
    """Save a failing HTTP exchange so it can be replayed offline.

    `phase` says what the request was FOR: "download" for a document fetch,
    "listing" for an agenda index page. Without it a replay cannot tell the two
    apart and will run a listing parser at a document, which on 2026-11-22
    reported `REPLAY FAIL: listing parsed 0 items` for a perfectly healthy Del
    Mar meeting-cancellation .docx. A false regression is worse than no replay,
    because it sends whoever reads it to fix a parser that is not broken.

    Returns the fixture path as a string, or None if nothing could be written.
    Never raises, for the same reason _append_jsonl does not.
    """
    try:
        run = run_id()
        out_dir = FAILURES_DIR / run
        out_dir.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^A-Za-z0-9_.-]", "-", str(agency or "unknown"))[:40]
        seq = len(list(out_dir.glob(f"{slug}-*.json"))) + 1
        path = out_dir / f"{slug}-{seq}.json"

        fixture = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "run_id": run,
            "agency": agency,
            "platform": platform,
            "phase": phase,
            "url": url,
            "method": method,
            "request_headers": _redact_headers(request_headers),
        }

        if response is not None:
            body = getattr(response, "content", b"") or b""
            fixture["status"] = getattr(response, "status_code", None)
            fixture["response_headers"] = _redact_headers(
                getattr(response, "headers", {})
            )
            fixture["body_bytes"] = len(body)
            fixture["body_truncated"] = len(body) > FIXTURE_BODY_LIMIT
            body = body[:FIXTURE_BODY_LIMIT]
            try:
                fixture["body"] = body.decode("utf-8")
                fixture["body_encoding"] = "utf-8"
            except UnicodeDecodeError:
                fixture["body"] = base64.b64encode(body).decode("ascii")
                fixture["body_encoding"] = "base64"

        if exc is not None:
            fixture["exc_type"] = type(exc).__name__
            fixture["exc_msg"] = str(exc)[:2000]
            fixture["traceback"] = "".join(
                traceback.format_exception(type(exc), exc, exc.__traceback__)
            )[-4000:]

        with open(path, "w") as f:
            json.dump(fixture, f, indent=2, default=str)
        return str(path)
    except Exception:
        return None
