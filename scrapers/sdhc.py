#!/usr/bin/env python3
"""
San Diego Housing Commission (SDHC) board documents from sdhc.org.

sdhc.org sits behind a Cloudflare challenge that plain requests fail (403,
`cf-mitigated: challenge`) but curl_cffi's Chrome fingerprint passes, and its
files under wp-content/uploads are not challenged at all (measured 2026-12-21).
So pages come through curl_cffi, with lib/cf_bypass.py as the fallback when the
challenge hardens, and documents through plain download_pdf.

The board's meetings page holds the current year; the archive has one page per
year (`?nr-year=2025`) back to 1996, the same table on each: a row whose first
cell is a date ("November 5, 2026 – Special Meeting") starts a meeting, and the
rows under it hold its agenda, staff reports (HCR..), presentations, resolutions
and the minutes it approved. Those minutes are of an earlier meeting, so they go
on the meeting their own text names.

Meetings are `sdhc-<yyyymmdd>`, body "Housing Commission", the rows
sd_hearings.py puts the board's videos on. Committee meetings (Audit,
Investment, Strategic Plan) are skipped. Documents are
`sdhc-<yyyymmdd>-<kind>-<file stem>.pdf`.

Usage:
    python sdhc.py fetch [--max-seconds N]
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

from civic_utils import agency_data_dir, download_pdf, extract_text, load_json, save_json, safe_filename

HOST = "https://sdhc.org"
MEETINGS = HOST + "/governance-legislative-affairs/sdhc-board-of-commissioners/meetings/"
ARCHIVE = MEETINGS + "meetings-archive/?nr-year={year}"
BODY = "Housing Commission"
COMMITTEE = re.compile(r"committee", re.I)
ADJOURNED = re.compile(r"adjourned", re.I)
# Not documents, or letters from the public rather than the commission's record.
SKIP_LINK = re.compile(r"video|audio|public comment", re.I)
SKIP_HOST = re.compile(r"youtube\.com|youtu\.be", re.I)
_MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
_DATE = re.compile(rf"\b({_MONTHS})\.?\s+(\d{{1,2}}),?\s*(\d{{4}})", re.I)
MAX_FAILS = 5  # failed downloads in a row: the files are challenged too, so stop


def _date(text):
    m = _DATE.search(text or "")
    if not m:
        return None
    try:
        return datetime.strptime(f"{m.group(1)[:3]} {m.group(2)} {m.group(3)}", "%b %d %Y").date().isoformat()
    except ValueError:
        return None


def _kind(text):
    t = text.lower()
    for kind, words in (("agenda", ("agenda", "notice")), ("minutes", ("minutes",)),
                        ("presentation", ("presentation",)), ("resolution", ("resolution",))):
        if any(w in t for w in words):
            return kind
    return "report" if re.search(r"\bH[AC]R?\d", text) else "attachment"


def parse_page(html, page_url=MEETINGS):
    """({iso: {"adjourned": bool}}, [(iso, kind, absolute url, link text)]) for board meetings."""
    soup = BeautifulSoup(html, "lxml")
    table = soup.select_one("table.table-meeting")
    meetings, docs, seen = {}, [], set()
    if table is None:
        return meetings, docs
    current = None
    for tr in table.find_all("tr"):
        cells = tr.find_all("td")
        if not cells:
            continue
        head = cells[0].get_text(" ", strip=True)
        if head:
            iso = _date(head)
            current = None if (not iso or COMMITTEE.search(head)) else iso
            if current:
                m = meetings.setdefault(current, {"adjourned": True})
                m["adjourned"] = m["adjourned"] and bool(ADJOURNED.search(head))
        if not current:
            continue
        for cell in cells[1:]:
            cell_text = cell.get_text(" ", strip=True)
            for a in cell.find_all("a"):
                href, text = a.get("href") or "", a.get_text(" ", strip=True)
                if not href or SKIP_HOST.search(href) or SKIP_LINK.search(text):
                    continue
                url = urljoin(page_url, href)
                if urlparse(url).netloc.removeprefix("www.") != "sdhc.org" or url in seen:
                    continue
                seen.add(url)
                kind = _kind(text)
                iso = current
                if kind == "minutes":
                    # "Approval of the September 11, 2026, Regular Meeting minutes"
                    iso = _date(cell_text) or _date(text) or current
                docs.append((iso, kind, url, text or cell_text[:60]))
    return meetings, docs


class _Pages:
    """GET sdhc.org pages: curl_cffi first, a solved browser session if challenged."""

    def __init__(self):
        from curl_cffi import requests as cffi_requests
        self._cffi = cffi_requests
        self._cookies = None
        self._ua = None

    def get(self, url):
        if self._cookies is None:
            r = self._cffi.get(url, impersonate="chrome", timeout=60)
            if r.status_code < 400 and "cf-mitigated" not in r.headers:
                return r.text
            print(f"  sdhc.org challenged curl_cffi ({r.status_code}); solving in a browser", flush=True)
            from lib.cf_bypass import CloudflareSession
            with CloudflareSession() as cf:
                self._cookies = cf.solve(url) or {}
                self._ua = cf.user_agent
        from lib import http
        r = http.get(url, timeout=60, cookies=self._cookies,
                     headers={"User-Agent": self._ua} if self._ua else None)
        r.raise_for_status()
        if "cf-mitigated" in r.headers:
            raise RuntimeError(f"sdhc.org challenge not cleared for {url}")
        return r.text


def fetch(slug, state, deadline, since=""):
    """Download new SDHC board documents dated `since` (YYYY-MM-DD) or later,
    until `deadline`. Returns documents added."""
    data_dir = agency_data_dir(slug)
    docs_dir, meetings_dir = data_dir / "documents", data_dir / "meetings"
    docs_dir.mkdir(parents=True, exist_ok=True)
    pages = _Pages()
    first = int(since[:4]) if since[:4].isdigit() else datetime.now().year
    meetings, rows = {}, []
    for year in range(datetime.now().year, first - 1, -1):
        if time.time() > deadline:
            break
        url = MEETINGS if year == datetime.now().year else ARCHIVE.format(year=year)
        m, d = parse_page(pages.get(url), url)
        for iso, info in m.items():
            meetings.setdefault(iso, {"adjourned": True, "url": url})
            meetings[iso]["adjourned"] = meetings[iso]["adjourned"] and info["adjourned"]
        rows += d
        time.sleep(1)
    if not meetings:
        raise RuntimeError("sdhc: listing parsed 0 meetings")

    for iso, info in meetings.items():
        if iso < since:
            continue
        mid = f"sdhc-{iso.replace('-', '')}"
        y, mo, d = iso.split("-")
        us = f"{mo}/{d}/{y}"
        mf = meetings_dir / mid / "meeting.json"
        m = load_json(mf) if mf.exists() else None
        if not isinstance(m, dict):
            m = {"body": BODY, "title": f"{BODY} - {us}", "date": us, "time": "",
                 "agenda_url": None, "id": mid, "source": "sdhc.org", "agency": slug}
        changed = not mf.exists()
        agenda = next((u for i, k, u, _ in rows if i == iso and k == "agenda"), None)
        for key, value in (("detail_url", info["url"]), ("agenda_url", agenda)):
            if value and not m.get(key):
                m[key], changed = value, True
        # A date whose only entry is an "Adjourned Meeting Notice": no meeting was held.
        if info["adjourned"] and not m.get("video_url") and not m.get("cancelled"):
            m["cancelled"], changed = True, True
        if changed:
            mf.parent.mkdir(parents=True, exist_ok=True)
            save_json(mf, m)
        state.setdefault("meetings", {}).setdefault(mid, {"body": BODY, "date": us,
                                                           "title": f"{BODY} - {us}"})

    rows = sorted((r for r in rows if r[0] >= since and r[0] in meetings), key=lambda r: r[0], reverse=True)
    added = fails = 0
    for iso, kind, url, text in rows:
        if time.time() > deadline:
            print("  Housing Commission: time budget spent")
            break
        mid = f"sdhc-{iso.replace('-', '')}"
        stem = safe_filename(Path(urlparse(url).path.rstrip("/")).stem, 60)
        dest = docs_dir / f"{mid}-{kind}-{stem}.pdf"
        if dest.exists():
            continue
        if download_pdf(url, dest):
            fails = 0
            extract_text(dest)
            added += 1
            print(f"  SDHC {iso} {kind}: {text[:60]}")
        else:
            fails += 1
            if fails >= MAX_FAILS:
                raise RuntimeError(f"sdhc: {fails} downloads in a row failed ({added} added first), last {url}")
        time.sleep(0.5)
    print(f"Housing Commission: {len(meetings)} meetings, {len(rows)} documents listed, {added} new")
    return added


def main():
    p = argparse.ArgumentParser(description="San Diego Housing Commission board (sdhc.org)")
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
