#!/usr/bin/env python3
"""
San Diego Planning Commission documents from sandiego.gov.

The Planning Commission is not in OnBase, and its Granicus view (8) stops in
July 2025, when it moved to YouTube. Its agendas, minutes and staff reports are
three Drupal pages on sandiego.gov, each with an /archive page, going back to
the early 2000s. Every page is one long list: a year heading, then per meeting
either a link whose text is the date ("December 17, 2026", "May 21") or a bold
date line followed by that meeting's links.

Meetings are `sdpc-<yyyymmdd>`, body "Planning Commission". Documents are
`sdpc-<yyyymmdd>-<kind>-<file stem>.pdf`.

Usage:
    python sd_planning.py fetch [--max-seconds N]
"""

import argparse
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
from bs4 import BeautifulSoup

from civic_utils import (
    agency_data_dir, download_pdf, extract_text, load_json, save_json, safe_filename,
    USER_AGENT,
)
from lib import http

BASE = "https://www.sandiego.gov/planning-commission/documents/"
PAGES = {  # kind: page paths, newest first
    "agenda": ["agenda", "agenda/archive"],
    "minutes": ["minutes", "minutes/archive"],
    "report": ["pcreports", "pcreports/archive"],
}
BODY = "Planning Commission"
# Letters from the public: often hundreds of pages, and not the commission's record.
SKIP_LINK = re.compile(r"public comment", re.I)
_MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
_DATE = re.compile(rf"^\s*({_MONTHS})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s*(\d{{4}}))?", re.I)
_YEAR = re.compile(r"^\s*((?:19|20)\d\d)\b")


def _date(text, year):
    m = _DATE.match(text or "")
    if not m:
        return None
    y = int(m.group(3) or year or 0)
    if not y:
        return None
    try:
        return datetime.strptime(f"{m.group(1)[:3]} {m.group(2)} {y}", "%b %d %Y").date().isoformat()
    except ValueError:
        return None


def parse_page(html, kind, page_url=BASE):
    """[(YYYY-MM-DD, absolute pdf url, link text)] in page order."""
    soup = BeautifulSoup(html, "lxml")
    # The page has several body fields (a link menu first); the list is the one
    # with the most PDF links.
    fields = soup.find_all("div", class_="field--name-body") or [soup]
    root = max(fields, key=lambda f: sum(".pdf" in (a.get("href") or "").lower()
                                         for a in f.find_all("a")))
    out = []
    year = None
    current = None
    for el in root.find_all(["h2", "h3", "h4", "strong", "p", "a"]):
        text = el.get_text(" ", strip=True)
        if el.name in ("h2", "h3", "h4"):
            y = _YEAR.match(text)
            d = _date(text, None)  # a heading may be the meeting date itself
            if y:
                year, current = int(y.group(1)), None
            elif d:
                year, current = int(d[:4]), d
            continue
        if el.name in ("strong", "p"):
            if el.find("a"):
                continue  # a paragraph holding a link: the link decides
            d = _date(text, year)
            if d:
                current = d
            continue
        href = el.get("href") or ""
        if ".pdf" not in href.lower():
            continue
        d = _date(text, year)
        if d:
            current = d
        if not current or SKIP_LINK.search(text):
            continue
        out.append((current, urljoin(page_url, href), text))
    return out


def fetch(slug, state, deadline, since=""):
    """Download new Planning Commission documents dated `since` (YYYY-MM-DD) or later,
    until `deadline`. Returns documents added."""
    data_dir = agency_data_dir(slug)
    docs_dir, meetings_dir = data_dir / "documents", data_dir / "meetings"
    docs_dir.mkdir(parents=True, exist_ok=True)
    session = http.session()
    session.headers["User-Agent"] = USER_AGENT
    found = added = 0
    rows = []
    for kind, paths in PAGES.items():
        for path in paths:
            url = BASE + path
            r = session.get(url, timeout=90)
            r.raise_for_status()
            got = parse_page(r.text, kind, url)
            found += len(got)
            rows += [(d, kind, u, t) for d, u, t in got]
    rows = [r for r in rows if r[0] >= since]
    rows.sort(key=lambda r: r[0], reverse=True)  # newest first under the time budget
    for iso, kind, url, text in rows:
        if time.time() > deadline:
            print("  Planning Commission: time budget spent")
            break
        mid = f"sdpc-{iso.replace('-', '')}"
        y, mo, d = iso.split("-")
        us = f"{mo}/{d}/{y}"
        mf = meetings_dir / mid / "meeting.json"
        if not mf.exists():
            mf.parent.mkdir(parents=True, exist_ok=True)
            save_json(mf, {"body": BODY, "title": f"{BODY} - {us}", "date": us, "time": "",
                           "agenda_url": None, "detail_url": BASE + "agenda", "id": mid,
                           "source": "sandiego.gov", "agency": slug})
        state.setdefault("meetings", {}).setdefault(mid, {"body": BODY, "date": us,
                                                           "title": f"{BODY} - {us}"})
        stem = safe_filename(Path(urlparse(url).path).stem, 60)
        dest = docs_dir / f"{mid}-{kind}-{stem}.pdf"
        if dest.exists():
            continue
        if download_pdf(url, dest, dead_link_ok=True):
            extract_text(dest)
            added += 1
            print(f"  PC {iso} {kind}: {text[:60]}")
        time.sleep(0.3)
    print(f"Planning Commission: {found} documents listed, {added} new")
    if not found:
        raise RuntimeError("sd_planning: every page listed no documents")
    return added


def main():
    p = argparse.ArgumentParser(description="San Diego Planning Commission (sandiego.gov)")
    sub = p.add_subparsers(dest="command")
    f = sub.add_parser("fetch")
    f.add_argument("--agency", default="san_diego")
    f.add_argument("--max-seconds", type=int, default=600)
    args = p.parse_args()
    if args.command != "fetch":
        p.print_help()
        return
    from civic_utils import load_agencies, rebuild_doc_index
    data_dir = agency_data_dir(args.agency)
    state_file = data_dir / "state.json"
    state = load_json(state_file) or {"meetings": {}}
    cfg = load_agencies(enabled_only=False)[args.agency]
    try:
        fetch(args.agency, state, time.time() + args.max_seconds,
              str(cfg.get("history_start") or ""))
    finally:
        save_json(state_file, state)
        rebuild_doc_index(args.agency, state, data_dir / "documents")


if __name__ == "__main__":
    main()
