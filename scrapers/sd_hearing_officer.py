#!/usr/bin/env python3
"""
San Diego Hearing Officer agendas and minutes from sandiego.gov.

The Hearing Officer decides process 3 permits, a common appeal point. Its videos come
from YouTube (scrapers/sd_hearings.py) onto `sdho-<yyyymmdd>` rows; this puts the
agenda and minutes PDFs on the same rows. Each list is a Drupal view, 30 meetings a
page (?page=N), newest first. The meeting date is in the link text ("Hearing Officer
Agenda December 16, 2026", "Hearing Officer August 19, 2026 Meeting Minutes"); the
<time> beside it is the posting date, not the meeting. Public comment attachments
and spreadsheets on the agendas page are skipped, as for the Planning Commission.

Documents are `sdho-<yyyymmdd>-<kind>-<file stem>.pdf`.
"""
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from civic_utils import (  # noqa: E402
    agency_data_dir, download_pdf, extract_text, load_json, save_json, safe_filename,
    USER_AGENT,
)
from lib import http  # noqa: E402

BASE = ("https://www.sandiego.gov/development-services/"
        "public-hearings-meetings-notices/hearing-officer/")
PAGES = {"agenda": "agendas", "minutes": "minutes"}
BODY = "Hearing Officer"
MAX_PAGES = 40  # the agendas view had 27 pages on 2026-12-29; `since` stops it far sooner
_MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
_DATE = re.compile(rf"\b({_MONTHS})\s+(\d{{1,2}}),?\s+(\d{{4}})\b", re.I)
_KIND_TEXT = {"agenda": re.compile(r"\bagenda\b", re.I),
              "minutes": re.compile(r"\bminutes\b", re.I)}


def parse_page(html, kind, page_url=BASE):
    """[(YYYY-MM-DD, absolute pdf url, link text)] for one list page, in page order."""
    soup = BeautifulSoup(html, "lxml")
    root = soup.find(class_="view-content") or soup
    out = []
    for a in root.find_all("a", href=True):
        href, text = a["href"], a.get_text(" ", strip=True)
        if not href.lower().endswith(".pdf") or not _KIND_TEXT[kind].search(text):
            continue
        m = _DATE.search(text)
        if not m:
            continue
        try:
            iso = datetime.strptime(f"{m.group(1)[:3]} {m.group(2)} {m.group(3)}",
                                    "%b %d %Y").date().isoformat()
        except ValueError:
            continue
        out.append((iso, urljoin(page_url, href), text))
    return out


def _dest(docs_dir, iso, kind, url):
    stem = safe_filename(Path(urlparse(url).path).stem, 60)
    return docs_dir / f"sdho-{iso.replace('-', '')}-{kind}-{stem}.pdf"


def fetch(slug, state, deadline, since=""):
    """Download Hearing Officer agendas and minutes dated `since` or later, newest first,
    until `deadline`. Returns documents added. Raises if no page lists anything."""
    data_dir = agency_data_dir(slug)
    docs_dir, meetings_dir = data_dir / "documents", data_dir / "meetings"
    docs_dir.mkdir(parents=True, exist_ok=True)
    session = http.session()
    session.headers["User-Agent"] = USER_AGENT
    rows = []
    list_error = None
    for kind, path in PAGES.items():
        for page in range(MAX_PAGES):
            if time.time() > deadline:
                break
            url = BASE + path + (f"?page={page}" if page else "")
            try:
                r = session.get(url, timeout=60)
                r.raise_for_status()
            except Exception as e:  # keep what the other list found; raise after
                list_error = list_error or e
                break
            got = parse_page(r.text, kind, url)
            rows += [(d, kind, u, t) for d, u, t in got]
            # Newest first: stop once a page runs dry, reaches back past `since`, or
            # holds nothing new, so a nightly run reads one page per list, not 27.
            if (not got or min(d for d, _, _ in got) < since
                    or all(_dest(docs_dir, d, kind, u).exists() for d, u, _ in got)):
                break
            time.sleep(1)
    found = len(rows)
    rows = sorted((r for r in rows if r[0] >= since), reverse=True)
    added = 0
    for iso, kind, url, text in rows:
        if time.time() > deadline:
            print("  Hearing Officer: time budget spent")
            break
        mid = f"sdho-{iso.replace('-', '')}"
        y, mo, d = iso.split("-")
        us = f"{mo}/{d}/{y}"
        mf = meetings_dir / mid / "meeting.json"
        m = load_json(mf) if mf.exists() else None
        dirty = not isinstance(m, dict)
        if dirty:
            m = {"body": BODY, "title": f"{BODY} - {us}", "date": us, "time": "",
                 "id": mid, "source": "sandiego.gov", "agency": slug}
        if m.get("agenda_url") in ("None", ""):
            m["agenda_url"], dirty = None, True  # sd_hearings wrote the string; it reads as a URL
        if kind == "agenda" and not m.get("agenda_url"):
            m["agenda_url"], dirty = url, True  # the doctor chases a row with a URL
        if dirty:
            mf.parent.mkdir(parents=True, exist_ok=True)
            save_json(mf, m)
        state.setdefault("meetings", {}).setdefault(mid, {"body": BODY, "date": us,
                                                           "title": f"{BODY} - {us}"})
        dest = _dest(docs_dir, iso, kind, url)
        if dest.exists():
            continue
        if download_pdf(url, dest):
            extract_text(dest)
            added += 1
            print(f"  HO {iso} {kind}: {text[:60]}")
        time.sleep(0.5)
    print(f"Hearing Officer: {found} documents listed, {added} new")
    if list_error:
        raise list_error
    if not found:
        raise RuntimeError("sd_hearing_officer: no page listed a document")
    return added
