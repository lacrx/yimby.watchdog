#!/usr/bin/env python3
"""
Laserfiche Public Portal scraper — for agencies using portal.laserfiche.com.

Navigates folder tree via JSON API, downloads PDF documents.
Session established via plain GET — no headless browser needed.

Usage:
    python laserfiche.py fetch --agency poway [--years N]
    python laserfiche.py list --agency poway
"""

import argparse
import math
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
    meeting_needs_recheck,
)
import civic_utils

RECHECK_DAYS = getattr(civic_utils, "RECHECK_DAYS", 90)

PORTAL_BASE = "https://portal.laserfiche.com/Portal"
RATE_LIMIT_RETRIES = 3
FULL_WALK_DAYS = 7

YEAR_RE = re.compile(r'(\d{4})')
CANCEL_RE = re.compile(r"cancel", re.IGNORECASE)
DECADE_RE = re.compile(r'(\d{4})-(\d{4})')


class LaserficheClient:
    def __init__(self, repo, browse_id=None):
        self.repo = repo
        self.session = http.session()
        # 429 is handled in _post, with the wait the portal asks for; fast retries only burn the window.
        policy = http.retry_policy()
        policy.status_forcelist = frozenset(s for s in policy.status_forcelist if s != 429)
        adapter = HTTPAdapter(max_retries=policy)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)
        self.session.headers["User-Agent"] = USER_AGENT
        self.api_headers = {
            "Content-Type": "application/json; charset=utf-8",
            "X-Requested-With": "XMLHttpRequest",
        }
        url = f"{PORTAL_BASE}/Browse.aspx?repo={repo}"
        if browse_id:
            url += f"&id={browse_id}"
        self.session.get(url, timeout=15)
        self.api_headers["Referer"] = url

    def _post(self, endpoint, payload):
        """POST to the portal. A 429 waits Retry-After (or 60/120/240 s) and retries."""
        # Once a request has used up every retry on 429, the portal is still limiting us:
        # later requests in this run fail fast instead of each waiting out the backoff again.
        retries = 0 if getattr(self, "rate_limited", False) else RATE_LIMIT_RETRIES
        for attempt in range(retries + 1):
            r = self.session.post(
                f"{PORTAL_BASE}/{endpoint}",
                json=payload,
                headers=self.api_headers,
                timeout=15,
            )
            if r.status_code != 429:
                break
            if attempt == retries:
                self.rate_limited = True
                break
            try:
                wait = float(r.headers.get("Retry-After"))
            except (TypeError, ValueError):
                wait = None
            if wait is None or not math.isfinite(wait) or wait < 0:
                wait = 60 * 2 ** attempt
            time.sleep(min(wait, 300))
        r.raise_for_status()
        return r.json().get("data", {})

    def get_folder_ids(self, folder_id):
        data = self._post(
            "FolderListingService.aspx/GetFolderListingIds",
            {"repoName": self.repo, "folderId": folder_id,
             "sortColumn": "Name", "sortAscending": True},
        )
        return [int(x) for x in data] if isinstance(data, list) else []

    def get_folder_info(self, folder_id):
        """Returns folder dict, or None if entry is a document."""
        data = self._post(
            "FolderListingService.aspx/GetFolderListing2",
            {"repoName": self.repo, "folderId": folder_id,
             "getNewListing": True, "start": 0, "end": 5,
             "sortColumn": "Name", "sortAscending": False},
        )
        if data.get("failed") and "Mismatched entry type" in str(data.get("errMsg", "")):
            return None
        return data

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
        try:
            r = self.session.get(url, timeout=120)
            status, challenged = r.status_code, "cf-mitigated" in r.headers or r.status_code in (403, 429, 503)
            if status == 200 and b"%PDF" in r.content[:10]:
                dest_path.write_bytes(r.content)
                return True
        except Exception as e:  # noqa: BLE001  a network error is a failed download, logged below
            status, challenged = type(e).__name__, False
        if challenged and civic_utils._try_browser_bypass(url, dest_path):
            return True
        civic_utils.log_failure(civic_utils._agency_from_path(dest_path), "laserfiche download",
                                platform="laserfiche", url=url, status=status,
                                msg="challenged; browser bypass failed" if challenged else "no PDF")
        return False


def extract_date(name, metadata=None):
    if metadata and metadata.get("fInfo"):
        for field in metadata["fInfo"]:
            if "date" in field.get("name", "").lower() and field.get("values"):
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


def collect_docs(client, folder_id, min_year, max_year, depth=0):
    """Recursively find documents. Returns [(entry_id, parent_folder_name)]."""
    if depth > 6:
        return []

    child_ids = client.get_folder_ids(folder_id)
    if not child_ids:
        return []

    first = client.get_folder_info(child_ids[0])
    time.sleep(0.2)

    if first is None:
        info = client.get_folder_info(folder_id)
        parent_name = info.get("name", "") if info else ""
        return [(cid, parent_name) for cid in child_ids]

    results = []
    for cid in child_ids:
        info = client.get_folder_info(cid)
        time.sleep(0.2)
        if info is None:
            continue
        name = info.get("name", "")
        if not folder_in_year_range(name, min_year, max_year):
            continue
        results.extend(collect_docs(client, cid, min_year, max_year, depth + 1))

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

    client = LaserficheClient(repo, browse_id)
    print(f"Fetching {cfg.get('name', slug)} meetings (Laserfiche)...")

    new_meetings = 0
    doc_count = 0
    failed_bodies = []

    # A full walk of every year folder is hundreds of portal requests; the portal rate-limits
    # that. Walk only the recheck window unless the last full walk is a week old.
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

    for body, folder_id in body_folders.items():
        print(f"\n  {body} (folder {folder_id})...")

        try:
            raw_docs = collect_docs(client, folder_id, walk_min_year, max_year)
        except requests.RequestException as e:
            resp = getattr(e, "response", None)
            civic_utils.log_failure(
                slug, "laserfiche listing", platform="laserfiche",
                status=getattr(resp, "status_code", type(e).__name__),
                url=f"{PORTAL_BASE}/Browse.aspx?repo={repo}&id={folder_id}",
                msg=f"{body}: {e}; Retry-After={getattr(resp, 'headers', {}).get('Retry-After')}")
            failed_bodies.append(body)
            continue
        print(f"    {len(raw_docs)} documents found")

        meetings = {}

        for entry_id, parent_name in raw_docs:
            parent_date = extract_date(parent_name)

            if parent_date and parent_date.year >= min_year:
                dt = parent_date
                doc_name = parent_name
            else:
                info = client.get_doc_info(entry_id)
                time.sleep(0.2)
                ext = info.get("extension", "")
                if ext and ext.lower() != "pdf":
                    continue
                doc_name = info.get("name", str(entry_id))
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

        for mid, meeting in sorted(meetings.items()):
            mdir = meetings_dir / mid
            mdir.mkdir(exist_ok=True)

            is_new = mid not in state.get("meetings", {})
            meta = {k: v for k, v in meeting.items() if k != "docs"}
            save_json(mdir / "meeting.json", meta)

            if is_new:
                new_meetings += 1
                print(f"    NEW: {meeting['title']}")

            if mid in state["meetings"] and not getattr(args, "deep", False):
                if not meeting_needs_recheck(mid, docs_dir, meeting.get("date", ""), max_age_days=RECHECK_DAYS):
                    continue
                print(f"    RECHECK: {meeting['title']} (no documents yet)")

            for entry_id, doc_name in meeting["docs"]:
                fname = safe_filename(doc_name, max_len=60)
                dest = docs_dir / f"{mid}-{fname}.pdf"
                if dest.exists():
                    continue
                if client.download_pdf(entry_id, dest):
                    text = extract_text(dest)
                    if text:
                        doc_count += 1
                    time.sleep(0.5)
                else:
                    print(f"      Failed: {doc_name[:50]}")

            state["meetings"][mid] = {
                "fetched": datetime.now().isoformat(),
                "body": body,
                "date": meeting.get("date", ""),
            }

    state["last_fetch"] = datetime.now().isoformat()
    if full_walk and not failed_bodies:
        state["last_full_walk"] = state["last_fetch"]
    rebuild_doc_index(slug, state, docs_dir)
    save_json(state_file, state)
    log_discovery(slug, meetings_new=new_meetings, docs_new=doc_count)
    print(f"\nDone. {new_meetings} new meetings, {doc_count} documents extracted.")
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
