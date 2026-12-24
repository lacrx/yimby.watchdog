#!/usr/bin/env python3
"""
Municode Meetings scraper — Drupal-based municipal meeting portal.

Scrapes meeting listings from the calendar page, fetches agenda packet PDFs
from Azure blob storage, extracts text.

Usage:
    python municode.py fetch --agency escondido [--years N] [--deep]
    python municode.py list --agency escondido

Requires: requests, beautifulsoup4, lxml
"""

import argparse
import hashlib
import json
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
from lib import http

import requests
from bs4 import BeautifulSoup

from civic_utils import (
    download_pdf, extract_text, save_json, load_json,
    load_agencies, agency_data_dir, USER_AGENT,
    safe_filename, cmd_list_meetings, rebuild_doc_index, log_discovery,
    meeting_needs_recheck, unwatched,
)
import civic_utils

RECHECK_DAYS = getattr(civic_utils, 'RECHECK_DAYS', 90)
MAX_LIST_PAGES = 60

BODY_CODES = {
    "bc-citycouncil": "City Council",
    "bc-pc": "Planning Commission",
    "bc-library": "Library Board of Trustees",
    "bc-arts": "Public Art Commission",
    "bc-tc": "Transportation Commission",
    "bc-usm": "Utilities Subcommittee",
    "bc-bsm": "Budget Subcommittee",
    "bc-baab": "Building Advisory and Appeals Board",
    "bc-hpc": "Historic Preservation Commission",
    "bc-scsm": "Sister Cities Subcommittee",
    "bc-mi": "Measure I Citizens' Oversight Committee",
}


def fetch_meeting_list(base_url, page=0):
    """Fetch one page of the meetings listing (newest first)."""
    url = base_url + "/" + (f"?page={page}" if page else "")
    resp = http.get(url, timeout=30, headers={"User-Agent": USER_AGENT})
    resp.raise_for_status()
    return resp.text


def fetch_all_meetings(base_url, cutoff_date):
    """Follow ?page=N until the listing runs out, repeats, or passes the cutoff.

    Returns all parsed meetings on the pages visited (unfiltered by cutoff;
    the caller filters). Raises on a page-0 failure; later page failures
    just end pagination.
    """
    all_meetings = []
    seen = set()
    for page in range(MAX_LIST_PAGES):
        try:
            html = fetch_meeting_list(base_url, page)
        except requests.RequestException:
            if page == 0:
                raise
            print(f"  Listing page {page} failed; stopping pagination")
            break
        rows = parse_meeting_list(html, base_url, "")
        new_rows = [m for m in rows if m["meeting_id"] not in seen]
        if not new_rows:
            break
        seen.update(m["meeting_id"] for m in new_rows)
        all_meetings.extend(new_rows)
        if min(m["date"] for m in new_rows) < cutoff_date:
            break
        if "page=" not in html or not BeautifulSoup(html, "lxml").select("a[href*='page=']:not([href*='/bc-'])"):
            break
    return all_meetings


def parse_meeting_list(html, base_url, cutoff_date):
    """Parse meeting listing HTML into meeting dicts.

    Returns list of {url, date, body, body_code, title, meeting_id}.
    """
    soup = BeautifulSoup(html, "lxml")
    meetings = []
    seen_urls = set()

    links = soup.select("a[href*='/bc-'][href*='/page/']")
    for link in links:
        href = link.get("href", "")
        if href in seen_urls or "webform" in href:
            continue
        seen_urls.add(href)

        body_match = re.match(r"/bc-([^/]+)/page/(.+)", href)
        if not body_match:
            continue

        body_code = f"bc-{body_match.group(1)}"
        slug = body_match.group(2)
        body_name = BODY_CODES.get(body_code, body_code.replace("bc-", "").replace("-", " ").title())

        # The date cell precedes the link inside the same table row, so take
        # it from the link's own row (find_next would grab the NEXT row's date).
        row = link.find_parent("tr") or link.find_parent(class_=re.compile(r"views-row"))
        date_el = row.find("span", attrs={"content": True}) if row else None
        if not date_el:
            continue

        date_str = date_el["content"][:10]
        if date_str < cutoff_date:
            continue

        cancelled = "cancelled" in slug.lower()

        meeting_id = hashlib.md5(f"{body_code}-{slug}".encode()).hexdigest()[:12]

        meetings.append({
            "url": urljoin(base_url + "/", href.lstrip("/")),
            "path": href,
            "date": date_str,
            "body": body_name,
            "body_code": body_code,
            "title": link.get_text(strip=True),
            "meeting_id": meeting_id,
            "cancelled": cancelled,
        })

    return meetings


def fetch_meeting_documents(meeting_url):
    """Fetch meeting detail page and extract document links."""
    resp = http.get(meeting_url, timeout=30,
                        headers={"User-Agent": USER_AGENT})
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "lxml")
    docs = []

    for link in soup.select("a[href*='mccmeetings.blob']"):
        href = link.get("href", "")
        title = link.get_text(strip=True) or "Agenda Packet"
        if href.endswith(".pdf"):
            docs.append({"url": href, "title": title})

    return docs


def _norm_body(b):
    return re.sub(r"\s+", " ", (b or "")).strip().lower()


def reconcile_orphans(slug, meetings_dir, docs_dir, listed=None):
    """Mark unreachable duplicate rows superseded_by the row that has the docs.

    Municode renumbers a meeting's page slug (planning-commission-meeting-262
    becomes -263, say), and meeting_id is a hash of that slug. A renumbered
    meeting therefore lands in a brand new row while the old one is orphaned:
    it has dropped out of the listing, so no later run ever revisits it, and
    it keeps no url, so nothing can be fetched for it either. Those orphans
    then read as meetings whose documents are missing when the documents are
    in fact filed under the new id.

    Only rows with no url are candidates (a row still in the listing gets its
    url rewritten every run, so a missing one means the row has dropped out),
    and only when a same-body row that does hold documents sits on the same
    day or the next one. The off-by-one comes from the old listing parser
    taking the date from the adjacent table row; every orphan here that has a
    documented twin is exactly one day behind it, none are behind by two or
    ahead by any.

    An orphan with no documented twin is marked stale instead, but only on the
    evidence of `listed` (the listing parsed in this same run): its body has to
    appear in the listing, so a partial or failed parse cannot condemn anything,
    and its own date has to be absent for that body. A row holding no url, no
    documents and no place in the listing describes a meeting the portal no
    longer says happened. Without `listed` the orphan is left alone, because a
    real gap read as stale would defeat the coverage check.
    """
    rows = []
    for mdir in meetings_dir.iterdir():
        mf = mdir / "meeting.json"
        meta = load_json(mf) if mf.exists() else None
        if isinstance(meta, dict):
            rows.append((mdir.name, mf, meta))

    def has_docs(mid):
        return any(f.name.startswith(mid + "-") and f.stat().st_size > 0
                   for f in docs_dir.iterdir()) if docs_dir.exists() else False

    documented = [(i, m) for i, _, m in rows
                  if m.get("date") and m.get("url") and has_docs(i)]

    # (body, date) pairs the portal currently advertises, and the bodies it
    # advertised at all. A body missing from the second set means this run
    # never saw its pages, so none of its rows can be judged.
    live_pairs, live_bodies, live_dates = set(), set(), []
    for r in (listed or []):
        if r.get("body") and r.get("date"):
            live_pairs.add((_norm_body(r["body"]), r["date"]))
            live_bodies.add(_norm_body(r["body"]))
            live_dates.append(r["date"])
    # The listing is cut off at a year boundary, so a row older than anything
    # it carries is outside the evidence, not missing from it.
    oldest_listed = min(live_dates) if live_dates else None

    marked = 0
    staled = 0
    for oid, omf, om in rows:
        if om.get("url") or om.get("superseded_by") or not om.get("date"):
            continue
        if has_docs(oid):
            continue  # unreachable but not empty; leave it as its own record
        try:
            od = datetime.strptime(om["date"], "%Y-%m-%d")
        except (ValueError, TypeError):
            continue
        pick = None
        for offset in (0, 1):
            want = (od + timedelta(days=offset)).strftime("%Y-%m-%d")
            pick = next((i for i, m in documented
                         if m["date"] == want
                         and _norm_body(m.get("body")) == _norm_body(om.get("body"))), None)
            if pick:
                if offset:
                    print(f"  Superseded: {oid} ({om['date']} {om.get('body')}) "
                          f"-> {pick} on {want}")
                break
        if pick is None:
            body = _norm_body(om.get("body"))
            if (oldest_listed and om["date"] >= oldest_listed
                    and body in live_bodies
                    and (body, om["date"]) not in live_pairs
                    and not om.get("stale")):
                om["stale"] = True
                om["stale_reason"] = ("municode: no url, no documents, and no "
                                      "listing entry for this body on this date")
                save_json(omf, om)
                staled += 1
                print(f"  Stale: {oid} ({om['date']} {om.get('body')}) "
                      f"is not in the listing")
            continue
        om["superseded_by"] = pick
        save_json(omf, om)
        marked += 1
    if marked:
        print(f"  Superseded: marked {marked} orphaned row(s) that duplicate a documented meeting")
    if staled:
        print(f"  Stale: marked {staled} orphaned row(s) the listing no longer carries")
    return marked + staled


def cmd_fetch(args):
    agencies = load_agencies(enabled_only=False)
    slug = args.agency
    if slug not in agencies:
        print(f"Unknown agency: {slug}")
        sys.exit(1)

    cfg = agencies[slug]
    if cfg["platform"] != "municode":
        print(f"{slug} is not a Municode agency (platform: {cfg['platform']})")
        sys.exit(1)

    base_url = cfg["base_url"].rstrip("/")
    data_dir = agency_data_dir(slug)
    docs_dir = data_dir / "documents"
    meetings_dir = data_dir / "meetings"
    state_file = data_dir / "state.json"

    for d in [docs_dir, meetings_dir]:
        d.mkdir(parents=True, exist_ok=True)

    state = load_json(state_file) or {"last_fetch": None, "meetings": {}}

    years = float(args.years) if args.years else 1
    cutoff_date = (datetime.now() - timedelta(days=365 * years)).strftime("%Y-%m-%d")

    print(f"Fetching {cfg['name']} meetings (Municode Meetings)...")
    try:
        listed = fetch_all_meetings(base_url, cutoff_date)
    except requests.RequestException as e:
        print(f"ERROR: {cfg['name']}: listing fetch failed: {e}")
        sys.exit(3)
    meetings = [m for m in listed if m["date"] >= cutoff_date]
    print(f"  {len(meetings)} meetings found (since {cutoff_date})")

    new_count = 0
    doc_count = 0

    for meeting in meetings:
        mid = meeting["meeting_id"]
        mdir = meetings_dir / mid
        mdir.mkdir(exist_ok=True)

        meeting_file = mdir / "meeting.json"
        is_new = not meeting_file.exists()
        meeting_meta = load_json(meeting_file) if not is_new else {}

        # The live listing is authoritative for date/body: repair stale values.
        if is_new:
            meeting_meta = {
                "body": meeting["body"],
                "date": meeting["date"],
                "id": mid,
                "source": "municode",
                "agency": slug,
                "documents": [],
                "url": meeting["url"],
            }
        else:
            if meeting_meta.get("date") != meeting["date"]:
                print(f"  FIX DATE: {mid} {meeting_meta.get('date')} -> {meeting['date']} ({meeting['body']})")
            meeting_meta.update({"body": meeting["body"], "date": meeting["date"],
                                 "url": meeting["url"]})
        if meeting["cancelled"]:
            meeting_meta["cancelled"] = True
        save_json(meeting_file, meeting_meta)
        if is_new:
            new_count += 1

        st = state["meetings"].setdefault(mid, {})
        st["body"] = meeting["body"]
        st["date"] = meeting["date"]

        if meeting["cancelled"] or unwatched(slug, meeting["body"]):
            continue  # an unwatched body is listed, never downloaded

        if st.get("fetched") and not args.deep and not is_new:
            if not meeting_needs_recheck(mid, docs_dir, meeting["date"], max_age_days=RECHECK_DAYS):
                continue
            print(f"  RECHECK: {meeting['date']} {meeting['body']} (no documents yet)")
        elif is_new or args.deep:
            print(f"  {'NEW: ' if is_new else ''}{meeting['date']} {meeting['body']}")

        try:
            docs = fetch_meeting_documents(meeting["url"])
        except Exception as e:
            print(f"  Detail page failed for {meeting['date']} {meeting['body']} ({mid}): {e}")
            continue
        time.sleep(0.5)

        doc_meta = []
        for doc in docs:
            fname = f"{mid}-{safe_filename(doc['title'])}.pdf"
            dest = docs_dir / fname
            if dest.exists():
                doc_meta.append({"title": doc["title"], "file": fname})
                continue

            if download_pdf(doc["url"], dest):
                text = extract_text(dest)
                if text:
                    doc_count += 1
                doc_meta.append({"title": doc["title"], "file": fname})
                time.sleep(0.5)

        meeting_meta["documents"] = doc_meta
        save_json(meeting_file, meeting_meta)

        st["fetched"] = datetime.now().isoformat()

    state["last_fetch"] = datetime.now().isoformat()
    reconcile_orphans(slug, meetings_dir, docs_dir, listed=listed)
    rebuild_doc_index(slug, state, docs_dir)
    save_json(state_file, state)
    log_discovery(slug, meetings_found=len(meetings), meetings_new=new_count, docs_new=doc_count)
    print(f"\nDone. {new_count} new meetings, {doc_count} documents extracted.")
    if not listed:
        print(f"ERROR: {cfg['name']}: listing parsed 0 meetings")
        sys.exit(3)


def cmd_list(args):
    cmd_list_meetings(args.agency)


def main():
    parser = argparse.ArgumentParser(description="Municode Meetings scraper")
    sub = parser.add_subparsers(dest="command")

    p_fetch = sub.add_parser("fetch")
    p_fetch.add_argument("--agency", required=True)
    p_fetch.add_argument("--years", default="1")
    p_fetch.add_argument("--deep", action="store_true")

    p_list = sub.add_parser("list")
    p_list.add_argument("--agency", required=True)

    args = parser.parse_args()
    if args.command == "fetch":
        cmd_fetch(args)
    elif args.command == "list":
        cmd_list(args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
