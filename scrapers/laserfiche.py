#!/usr/bin/env python3
"""
Laserfiche Public Portal scraper — for agencies using portal.laserfiche.com.

Navigates folder tree via JSON API, downloads PDF documents.
Session established via plain GET — no headless browser needed.

Be a polite client (2026-12-29). The portal sits behind Cloudflare, which answered our
~400-request nightly walk with a challenge (429 or 403 with cf-mitigated) and kept workhorse
out for about ten minutes at a time; every retry extended it. So: one request at a time at
MIN_INTERVAL, one listing call per folder (names come back with it), no listing of meeting
folders we already hold, and at the first challenge stop and leave the host alone for
BLOCK_COOLDOWN_MIN, across agencies, since Poway and Vista share the host and our address.

Usage:
    python laserfiche.py fetch --agency poway [--years N]
    python laserfiche.py list --agency poway
"""

import argparse
import json
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
from lib import http


from civic_utils import (
    extract_text, save_json, load_json,
    safe_filename, agency_data_dir, load_agencies, rebuild_doc_index,
    cmd_list_meetings, log_discovery, USER_AGENT,
)
import civic_utils

RECHECK_DAYS = getattr(civic_utils, "RECHECK_DAYS", 90)

PORTAL_BASE = "https://portal.laserfiche.com/Portal"
MIN_INTERVAL = 1.5  # seconds between any two requests to the portal
BLOCK_COOLDOWN_MIN = 60
FULL_WALK_DAYS = 7
DOC_GIVE_UP_RUNS = 3
# No new download starts after this, so a slow night ends inside the pipeline's 30-minute
# PHASE_TIMEOUT with state saved, instead of being killed with nothing recorded.
RUN_SECONDS = 25 * 60
DOWNLOAD_BUDGET = 150  # documents per agency per run; a backlog drains newest first over nights
LISTING_PAGE = 500

YEAR_RE = re.compile(r'(\d{4})')
CANCEL_RE = re.compile(r"cancel", re.IGNORECASE)
DECADE_RE = re.compile(r'(\d{4})-(\d{4})')


class PortalBlocked(requests.RequestException):
    """Cloudflare challenged us. Retrying only extends the block, so the run stops here."""


def _block_file():
    return civic_utils.DATA_DIR / ".laserfiche-blocked-until"


def blocked_until():
    """Epoch seconds until which the portal is left alone, or 0."""
    try:
        until = float(_block_file().read_text().strip())
    except (OSError, ValueError):
        return 0.0
    return until if until > time.time() else 0.0


def mark_blocked():
    try:
        _block_file().write_text(str(time.time() + BLOCK_COOLDOWN_MIN * 60))
    except OSError:
        pass


def bypass_unavailable():
    """The browser bypass will not run now: given up on this host, or another process holds it."""
    return (civic_utils._cf_bypass_dead or "portal.laserfiche.com" in civic_utils._cf_dead_domains
            or time.time() < civic_utils._cf_busy_until)


def is_challenge(r):
    """A rate-limit or bot challenge: 429 of any kind, or anything Cloudflare marked."""
    return r.status_code == 429 or "cf-mitigated" in r.headers


def _page_title(r):
    m = re.search(rb"<title>(.*?)</title>", (getattr(r, "content", b"") or b"")[:2048], re.I | re.S)
    return m.group(1).decode("utf-8", "replace").strip() if m else ""


class LaserficheClient:
    def __init__(self, repo, browse_id=None):
        self.repo = repo
        self.session = http.session()
        # A 429 or 503 here can be a Cloudflare challenge, not a quota or an outage: never retry
        # it, so is_challenge sees the first one. A real outage fails the body until next run.
        policy = http.retry_policy()
        policy.status_forcelist = frozenset(s for s in policy.status_forcelist if s not in (429, 503))
        adapter = HTTPAdapter(max_retries=policy)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)
        self.session.headers["User-Agent"] = USER_AGENT
        self.api_headers = {
            "Content-Type": "application/json; charset=utf-8",
            "X-Requested-With": "XMLHttpRequest",
        }
        self._last = 0.0
        self.requests = 0
        url = f"{PORTAL_BASE}/Browse.aspx?repo={repo}"
        if browse_id:
            url += f"&id={browse_id}"
        self._check(self._request("GET", url, timeout=15))
        self.api_headers["Referer"] = url

    def _request(self, method, url, **kwargs):
        wait = self._last + MIN_INTERVAL - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            return self.session.request(method, url, **kwargs)
        finally:
            self._last = time.monotonic()
            self.requests += 1

    def _check(self, r):
        if is_challenge(r):
            mark_blocked()
            raise PortalBlocked(
                f"{r.status_code} challenge from {r.url} (cf-mitigated={r.headers.get('cf-mitigated')}, "
                f"title={_page_title(r)!r}); leaving the portal alone for {BLOCK_COOLDOWN_MIN} min",
                response=r)
        r.raise_for_status()
        return r

    def _post(self, endpoint, payload):
        r = self._request("POST", f"{PORTAL_BASE}/{endpoint}", json=payload,
                          headers=self.api_headers, timeout=15)
        return self._check(r).json().get("data", {})

    def list_folder(self, folder_id):
        """Children of a folder as dicts with name, entryId, type (0 = folder) and extension.

        None if the entry is a document. One request per LISTING_PAGE children.
        """
        results, start = [], 0
        while True:
            data = self._post(
                "FolderListingService.aspx/GetFolderListing2",
                {"repoName": self.repo, "folderId": folder_id,
                 "getNewListing": True, "start": start, "end": start + LISTING_PAGE,
                 "sortColumn": "Name", "sortAscending": False},
            )
            if data.get("failed"):
                if "Mismatched entry type" in str(data.get("errMsg", "")):
                    return None
                raise requests.RequestException(f"listing folder {folder_id}: {data.get('errMsg')}")
            page = data.get("results") or []
            results.extend(page)
            start += LISTING_PAGE
            if not page or start >= int(data.get("totalEntries") or 0):
                return results

    def get_doc_info(self, entry_id):
        return self._post(
            "DocumentService.aspx/GetBasicDocumentInfo",
            {"repoName": self.repo, "entryId": entry_id},
        )

    def download_pdf(self, doc_id, dest_path):
        """Save one document as a PDF. True when a PDF landed at dest_path.

        Since about 2026-11-14 portal.laserfiche.com puts ElectronicFile.aspx behind a
        Cloudflare challenge (403, cf-mitigated: challenge), while the JSON listing API
        stays open. A challenged download goes to the shared browser bypass, the one
        eScribe uses. Any download that still fails is logged, so it cannot go quiet the
        way Vista and Poway did for weeks.
        """
        url = f"{PORTAL_BASE}/ElectronicFile.aspx?docid={doc_id}&repo={self.repo}"
        if bypass_unavailable():
            # The bypass gave up on this host for the run, or another process holds the browser;
            # another challenged GET per document only tells Cloudflare we are still hammering
            # it. cmd_fetch stops downloading here.
            return False
        try:
            r = self._request("GET", url, timeout=120)
            if r.status_code == 429:  # a rate limit, unlike the standing 403 on this endpoint
                self._check(r)
            status, challenged = r.status_code, "cf-mitigated" in r.headers or r.status_code in (403, 503)
            if status == 200 and civic_utils._save_pdf(r.content, dest_path):
                return True
        except PortalBlocked:
            raise
        except Exception as e:  # noqa: BLE001  a network error is a failed download, logged below
            status, challenged = type(e).__name__, False
        if challenged:
            try:
                if civic_utils._try_browser_bypass(url, dest_path, direct=True):
                    return True
            finally:
                self._last = time.monotonic()  # the browser's requests count toward the spacing
        civic_utils.log_failure(civic_utils._agency_from_path(dest_path), "laserfiche download",
                                platform="laserfiche", url=url, status=status,
                                msg="challenged; browser bypass failed" if challenged else "no PDF")
        return False


def extract_date(name, metadata=None):
    if metadata and metadata.get("fInfo"):
        # A "Meeting Date" field beats a posting/created date.
        fields = sorted(
            (f for f in metadata["fInfo"]
             if "date" in f.get("name", "").lower() and f.get("values")),
            key=lambda f: "meeting" not in f["name"].lower())
        for field in fields:
            for fmt in ["%m/%d/%Y", "%Y-%m-%d"]:
                try:
                    return datetime.strptime(field["values"][0], fmt)
                except ValueError:
                    continue

    m = re.search(r"(\d{4})\s+(?:AG\s+)?(\d{2})/(\d{2})", name)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass

    m = re.search(r"(\d{4})\s+(\d{2})-(\d{2})", name)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass

    m = re.search(r"(\d{2})/(\d{2})/(\d{4})", name)
    if m:
        try:
            return datetime(int(m.group(3)), int(m.group(1)), int(m.group(2)))
        except ValueError:
            pass

    m = re.search(r"(\d{2})-(\d{2})-(\d{4})", name)
    if m:
        try:
            return datetime(int(m.group(3)), int(m.group(1)), int(m.group(2)))
        except ValueError:
            pass

    return None


def folder_in_year_range(name, min_year, max_year):
    m = DECADE_RE.search(name)
    if m:
        return int(m.group(1)) <= max_year and int(m.group(2)) >= min_year

    years = [int(y) for y in YEAR_RE.findall(name)]
    if years:
        return any(min_year <= y <= max_year for y in years)

    return True


def collect_docs(client, folder_id, min_year, max_year, skip=None, depth=0, folder_name="",
                 imaged=None):
    """Recursively find documents. Returns [(entry_id, parent_folder_name, doc_name)].

    `skip(name)` True means a subfolder is not listed at all: a meeting folder we already hold.
    `imaged`, a one-item list, counts the scanned entries skipped, so the log says so.
    """
    if depth > 6:
        return []
    children = client.list_folder(folder_id) or []
    results = []
    for child in children:
        name = child.get("name", "")
        if child.get("type") == 0:
            if not folder_in_year_range(name, min_year, max_year) or (skip and skip(name)):
                continue
            results.extend(collect_docs(client, child["entryId"], min_year, max_year,
                                        skip, depth + 1, name, imaged))
        elif (child.get("extension") or "").lower() == "pdf":
            results.append((child["entryId"], folder_name, name))
        elif imaged is not None:
            imaged[0] += 1
        # No extension is a scanned (imaged) entry with no electronic file: ElectronicFile.aspx
        # 404s it. Three such 404s used up the browser bypass's failure limit and every real
        # PDF after them went unfetched.
    return results


def make_meeting_id(slug, body, dt):
    body_slug = re.sub(r"[^a-z0-9]+", "-", body.lower()).strip("-")[:30]
    return f"{slug}-{body_slug}-{dt.strftime('%Y%m%d')}"


def cmd_fetch(args):
    agencies = load_agencies(enabled_only=False)
    slug = getattr(args, "agency", None)
    if not slug or slug not in agencies:
        print(f"Unknown agency: {slug}")
        sys.exit(1)

    cfg = agencies[slug]
    repo = cfg.get("laserfiche_repo")
    body_folders = cfg.get("body_folders", {})
    browse_id = cfg.get("laserfiche_browse_id")

    if not repo or not body_folders:
        print(f"Missing laserfiche_repo or body_folders for {slug}")
        sys.exit(1)

    data_dir = agency_data_dir(slug)
    docs_dir = data_dir / "documents"
    meetings_dir = data_dir / "meetings"
    state_file = data_dir / "state.json"
    for d in [docs_dir, meetings_dir]:
        d.mkdir(parents=True, exist_ok=True)

    state = load_json(state_file) or {"last_fetch": None, "meetings": {}}
    years = float(args.years) if args.years else 1
    now = datetime.now()
    cutoff_dt = now - timedelta(days=365 * years)
    min_year = cutoff_dt.year
    max_year = now.year + 1

    print(f"Fetching {cfg.get('name', slug)} meetings (Laserfiche)...")
    until = blocked_until()
    if until:
        msg = (f"portal challenged us earlier; leaving it alone until "
               f"{datetime.fromtimestamp(until):%H:%M}")
        print(f"ERROR: {slug}: {msg}")
        civic_utils.log_failure(slug, "laserfiche listing", platform="laserfiche",
                                status="cooldown", msg=msg)
        sys.exit(1)
    try:
        client = LaserficheClient(repo, browse_id)
    except requests.RequestException as e:
        print(f"ERROR: {slug}: {e}")
        civic_utils.log_failure(slug, "laserfiche listing", platform="laserfiche",
                                status=getattr(getattr(e, "response", None), "status_code",
                                               type(e).__name__), msg=str(e))
        sys.exit(1)

    new_meetings = 0
    doc_count = 0
    failed_bodies = []
    blocked = False
    budget = DOWNLOAD_BUDGET

    # A full walk of every year folder is hundreds of portal requests. Walk only the recheck
    # window unless the last full walk is FULL_WALK_DAYS old.
    walk_min_year = min_year
    full_walk = True
    last_walk = state.get("last_full_walk")
    if state.get("last_fetch") and last_walk and not getattr(args, "deep", False):
        try:
            if now - datetime.fromisoformat(last_walk) < timedelta(days=FULL_WALK_DAYS):
                walk_min_year = max(min_year, (now - timedelta(days=RECHECK_DAYS)).year)
                full_walk = False
        except ValueError:
            pass

    # Held means recorded in state AND something on disk. The old code recorded meetings whose
    # downloads all failed; checking the disk lets those heal on their own, whatever their age.
    on_disk = {m.group(1) for f in docs_dir.iterdir()
               if (m := re.match(r"(.+?-\d{8})-", f.name))}

    def is_held(mid):
        return mid in state["meetings"] and mid in on_disk

    def held(body):
        """skip() for collect_docs: a meeting folder whose documents we already have."""
        def skip(name):
            dt = extract_date(name)
            return bool(dt) and is_held(make_meeting_id(slug, body, dt))
        return skip

    deep = getattr(args, "deep", False)
    doc_failures = state.setdefault("doc_failures", {})
    deadline = time.monotonic() + RUN_SECONDS
    imaged = [0]  # collect_docs counts skipped scanned entries here

    for body, folder_id in body_folders.items():
        if blocked:
            failed_bodies.append(body)
            continue
        print(f"\n  {body} (folder {folder_id})...")

        try:
            raw_docs = collect_docs(client, folder_id, walk_min_year, max_year,
                                    skip=None if deep else held(body), imaged=imaged)
        except requests.RequestException as e:
            blocked = isinstance(e, PortalBlocked)
            resp = getattr(e, "response", None)
            print(f"ERROR: {slug}: {body} listing: {e}")
            civic_utils.log_failure(
                slug, "laserfiche listing", platform="laserfiche",
                status=getattr(resp, "status_code", type(e).__name__),
                url=f"{PORTAL_BASE}/Browse.aspx?repo={repo}&id={folder_id}",
                msg=f"{body}: {e}")
            failed_bodies.append(body)
            continue
        print(f"    {len(raw_docs)} documents found")
        if imaged[0]:
            print(f"    {imaged[0]} scanned entries with no PDF file skipped")
            imaged[0] = 0

        meetings = {}
        listing_broke = False

        for entry_id, parent_name, doc_name in raw_docs:
            parent_date = extract_date(parent_name)

            if parent_date and parent_date.year >= min_year:
                dt = parent_date
                # The item's own name too: with the folder name alone every item in a Poway
                # packet got one filename, and only the first (often a public comment) was kept.
                doc_name = f"{parent_name} {doc_name}"
            else:
                dt = extract_date(doc_name)
                if not dt:
                    try:
                        info = client.get_doc_info(entry_id)
                    except requests.RequestException as e:
                        blocked = isinstance(e, PortalBlocked)
                        print(f"ERROR: {slug}: {e}")
                        civic_utils.log_failure(
                            slug, "laserfiche listing", platform="laserfiche",
                            status=getattr(getattr(e, "response", None), "status_code", type(e).__name__),
                            msg=f"{body}: {e}")
                        failed_bodies.append(body)
                        listing_broke = True
                        break
                    dt = extract_date(doc_name, info.get("metadata"))

            if not dt or dt < cutoff_dt:
                continue

            mid = make_meeting_id(slug, body, dt)
            if mid not in meetings:
                meetings[mid] = {
                    "id": mid,
                    "body": body,
                    "date": dt.strftime("%m/%d/%Y"),
                    "title": f"{body} — {dt.strftime('%b %d, %Y')}",
                    "agency": slug,
                    "source": "laserfiche",
                    "docs": [],
                }
            meetings[mid]["docs"].append((entry_id, doc_name))

        if listing_broke:
            # The documents after the break were never grouped: a meeting built from the rest
            # would be recorded as complete and then skipped as held for good.
            continue

        # Laserfiche has no cancelled flag: the clerk says so in the document name
        # ("Agenda Packet 2026 06-02 Cancelled"). Record it rather than letting the
        # row count as a held meeting with a packet.
        cancelled_count = 0
        for meeting in meetings.values():
            names = [n for _, n in meeting["docs"]]
            if names and all(CANCEL_RE.search(n) for n in names):
                meeting["cancelled"] = True
                cancelled_count += 1

        print(f"    {len(meetings)} meetings" +
              (f" ({cancelled_count} cancelled)" if cancelled_count else ""))

        for mid, meeting in sorted(meetings.items(), key=lambda kv: kv[1]["date"][6:] + kv[1]["date"][:5],
                                   reverse=True):
            if not blocked and budget > 0 and time.monotonic() > deadline:
                print(f"    Out of time after {RUN_SECONDS // 60} min; the rest waits for the next run.")
                budget = 0
            if blocked or budget <= 0:
                break
            mdir = meetings_dir / mid
            mdir.mkdir(exist_ok=True)

            is_new = mid not in state.get("meetings", {})
            meta = {k: v for k, v in meeting.items() if k != "docs"}
            save_json(mdir / "meeting.json", meta)

            if is_held(mid) and not deep:
                continue
            if mid in state["meetings"]:
                print(f"    RECHECK: {meeting['title']} (no documents yet)")

            failed_docs = 0
            for entry_id, doc_name in meeting["docs"]:
                # The entry id keeps two items with one truncated name from sharing a file.
                fname = safe_filename(doc_name, max_len=60)
                dest = docs_dir / f"{mid}-{fname}-{entry_id}.pdf"
                if dest.exists() or civic_utils.nofile_marker(dest).exists():
                    continue
                if budget <= 0:
                    failed_docs += 1  # left for the next run, not lost
                    break
                budget -= 1
                try:
                    ok = client.download_pdf(entry_id, dest)
                except PortalBlocked as e:
                    blocked = True
                    print(f"ERROR: {slug}: {e}")
                    civic_utils.log_failure(slug, "laserfiche download", platform="laserfiche",
                                            status=429, msg=str(e))
                    break
                key = str(entry_id)
                if not ok and bypass_unavailable():
                    # The bypass gave out or another process holds the browser, so this is no
                    # fault of the document: do not count it toward giving the document up, and
                    # stop downloading this run.
                    failed_docs += 1
                    budget = 0
                    break
                if ok:
                    doc_failures.pop(key, None)
                    if extract_text(dest):
                        doc_count += 1
                    continue
                print(f"      Failed: {doc_name[:50]}")
                doc_failures[key] = doc_failures.get(key, 0) + 1
                if doc_failures[key] < DOC_GIVE_UP_RUNS:
                    failed_docs += 1
                    continue
                # Failed on DOC_GIVE_UP_RUNS runs: mark it, so one dead document cannot hold its
                # meeting (and the newest-first budget) back every night. The doctor still sees
                # each failure in errors.jsonl.
                civic_utils.nofile_marker(dest).write_text(json.dumps(
                    {"entry_id": entry_id, "failed_runs": doc_failures.pop(key),
                     "marked": datetime.now().isoformat()}))
                civic_utils.log_failure(slug, "laserfiche download", platform="laserfiche",
                                        status="given up", msg=f"{doc_name[:60]}: failed on "
                                        f"{DOC_GIVE_UP_RUNS} runs; marked .nofile")

            # A meeting enters state only once nothing is left to fetch. Recorded with every
            # download failed, a meeting past RECHECK_DAYS was never tried again: 76 Vista
            # meetings were lost that way on 2026-12-29.
            if blocked or failed_docs:
                continue
            if is_new:
                new_meetings += 1
                print(f"    NEW: {meeting['title']}")
            state["meetings"][mid] = {
                "fetched": datetime.now().isoformat(),
                "body": body,
                "date": meeting.get("date", ""),
            }

    state["last_fetch"] = datetime.now().isoformat()
    # A walk that ran out of budget left meetings unrecorded; the narrow walk would not see
    # the older ones again, so keep walking in full until the backlog is gone.
    if full_walk and not failed_bodies and not blocked and budget > 0:
        state["last_full_walk"] = state["last_fetch"]
    rebuild_doc_index(slug, state, docs_dir)
    save_json(state_file, state)
    log_discovery(slug, meetings_new=new_meetings, docs_new=doc_count)
    print(f"\nDone. {new_meetings} new meetings, {doc_count} documents extracted.")
    print(f"{client.requests} portal requests.")
    if failed_bodies or blocked:
        if failed_bodies:
            print(f"Listing failed for: {', '.join(failed_bodies)}")
        sys.exit(1)


def cmd_list(args):
    slug = getattr(args, "agency", None)
    if slug:
        cmd_list_meetings(slug)


def main():
    parser = argparse.ArgumentParser(description="Laserfiche Public Portal scraper")
    sub = parser.add_subparsers(dest="command")

    p_fetch = sub.add_parser("fetch")
    p_fetch.add_argument("--agency", required=True)
    p_fetch.add_argument("--years", default="1")
    p_fetch.add_argument("--deep", action="store_true")

    sub.add_parser("list").add_argument("--agency", required=True)

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        sys.exit(0)

    {"fetch": cmd_fetch, "list": cmd_list}[args.command](args)


if __name__ == "__main__":
    main()
