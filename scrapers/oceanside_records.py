#!/usr/bin/env python3
"""
Oceanside commission documents from the city's records site.

From 2025 on, Legistar lists only City Council. The Planning Commission and the
other commissions publish agendas, staff reports and minutes on
records.ci.oceanside.ca.us instead, in a CivicaCMS file bank searchable by
document type and date range. Legistar also listed at most a page of each year
before #29, so this fills commission gaps there too.

Each document joins the meeting for its body and date: the Legistar row when one
exists (so a meeting is never counted twice), otherwise a new meeting
`osr-<body>-<yyyymmdd>`. Documents are saved as `<meeting_id>-r<blobid>-<kind>.pdf`
in data/oceanside/documents, which extract_structured and meeting_merge already
read.

Usage:
    python oceanside_records.py fetch [--years N]
"""

import argparse
import json
import re
import sys
import time
from datetime import date, datetime
from html import unescape
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

import requests

from civic_utils import agency_data_dir, download_pdf, extract_text, normalize_date

BASE = "https://records.ci.oceanside.ca.us"
SEARCH_URL = f"{BASE}/custom/filebank/archive-search-details.asp"
DATA_DIR = agency_data_dir("oceanside")
MEETINGS_DIR = DATA_DIR / "meetings"
DOCS_DIR = DATA_DIR / "documents"
UA = "Mozilla/5.0 (X11; Linux x86_64) yimby-watchdog/1.0"

# Document type ids from the file bank's archive search, measured 2026-12-02.
# Body name -> {kind: type id}. Body names match the Legistar ones so a
# document joins the Legistar meeting for the same body and date.
BODIES = {
    "Planning Commission": {"agenda": 59, "minutes": 97, "staff-report": 98},
    "Housing Commission": {"agenda": 53, "minutes": 87, "staff-report": 88},
    "Manufactured Home Fair Practices Commission": {"agenda": 56, "minutes": 71, "staff-report": 93},
    "Downtown Advisory Committee": {"agenda": 153, "minutes": 154, "staff-report": 155},
    "Historic Preservation Advisory Commission": {"agenda": 52, "minutes": 85, "staff-report": 86},
    "Economic Development Commission": {"agenda": 50, "minutes": 75, "staff-report": 82},
    "Utilities Commission": {"agenda": 69, "minutes": 116, "staff-report": 117},
    "Harbor and Beaches Advisory Committee": {"agenda": 51, "minutes": 83, "staff-report": 84},
    "Citizen Investment Oversight Committee": {"agenda": 169, "minutes": 172, "staff-report": 173},
    "Measure X Citizen Oversight Committee": {"agenda": 178, "minutes": 179, "staff-report": 180},
}

_ROW = re.compile(
    r'<td[^>]*width:80%[^>]*>([^<]*)</td>\s*<td[^>]*>\s*'
    r'<a href="([^"]*blobid=(\d+)[^"]*)"[^>]*>([^<]+)</a>', re.IGNORECASE)


def parse_search(html):
    """[(title, url, blobid, 'YYYY-MM-DD')] from an archive-search result page."""
    out = []
    for title, href, blobid, d in _ROW.findall(html):
        iso = normalize_date(unescape(d).strip())
        if not iso:
            continue
        url = href if href.startswith("http") else BASE + href
        out.append((unescape(title).strip(), unescape(url), blobid, iso))
    return out


_TITLE_DATE = re.compile(r"(?<!\d)(\d{1,2})-(\d{1,2})-(\d{4}|\d{2})(?!\d)")


def meeting_date(title, listed):
    """The meeting date a document belongs to, as YYYY-MM-DD.

    The listing date is when the file was posted: an agenda days before the
    meeting, minutes weeks after it. The title carries the meeting date
    ("09-25-23 PC Agenda", "PC Minutes 11-21-22"), so it wins when it is a real
    date within a year of the posting; a typo ("12-09-29") falls back.
    """
    m = _TITLE_DATE.search(title)
    if m:
        mo, d, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        y += 2000 if y < 100 else 0
        try:
            t = date(y, mo, d)
        except ValueError:
            return listed
        if abs((t - date.fromisoformat(listed)).days) <= 366:
            return t.isoformat()
    return listed


def search(session, type_id, start, end):
    resp = session.post(SEARCH_URL, timeout=60, data={
        "DocumentTypeID": type_id, "CatIds": str(type_id),
        "StartDate": start.strftime("%m/%d/%Y"), "EndDate": end.strftime("%m/%d/%Y"),
    })
    resp.raise_for_status()
    return parse_search(resp.text)


def _norm_body(body):
    return re.sub(r"[^a-z0-9]+", " ", (body or "").lower()).strip()


def _slug(body):
    return _norm_body(body).replace(" ", "-")


def legistar_index():
    """(normalized body, YYYY-MM-DD) -> meeting id, for live Legistar rows."""
    index = {}
    if not MEETINGS_DIR.exists():
        return index
    for mf in MEETINGS_DIR.glob("*/meeting.json"):
        try:
            m = json.loads(mf.read_text())
        except (ValueError, OSError):
            continue
        if not isinstance(m, dict) or m.get("stale") or m.get("superseded_by"):
            continue
        d = normalize_date((m.get("date") or "").strip())
        if d:
            index.setdefault((_norm_body(m.get("body")), d), mf.parent.name)
    return index


def meeting_id_for(body, iso, index):
    return index.get((_norm_body(body), iso)) or f"osr-{_slug(body)}-{iso.replace('-', '')}"


def is_cancelled(title):
    return "cancel" in title.lower()


_LEGISTAR_ITEM = re.compile(r"^\d+-\d+-")


def legistar_has(mid, kind, doc_names):
    """True when a Legistar meeting already holds this kind of document.

    Legistar names them <mid>-agenda.pdf, <mid>-minutes.pdf and, for staff
    reports, <mid>-<item id>-<name>.pdf. Fetching the records-site copy too
    would extract the same meeting twice.
    """
    if mid.startswith("osr-"):
        return False
    if kind in ("agenda", "minutes"):
        return f"{mid}-{kind}.pdf" in doc_names
    return any(n.startswith(f"{mid}-") and _LEGISTAR_ITEM.match(n) for n in doc_names)


def fetch(years, state):
    """Download new commission documents; record their meetings in `state`.

    `state` is oceanside.py's state.json dict, so rebuild_doc_index dates the
    documents. Returns the number of new documents.
    """
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    MEETINGS_DIR.mkdir(parents=True, exist_ok=True)
    today = date.today()
    start = date(today.year - (years - 1), 1, 1)
    session = requests.Session()
    session.headers["User-Agent"] = UA
    index = legistar_index()
    doc_names = {p.name for p in DOCS_DIR.iterdir()}
    new_docs = new_meetings = searched = found = 0

    for body, kinds in BODIES.items():
        for kind, type_id in kinds.items():
            rows = search(session, type_id, start, today)
            searched += 1
            found += len(rows)
            time.sleep(0.5)
            for title, url, blobid, listed in rows:
                if is_cancelled(title):
                    continue
                iso = meeting_date(title, listed)
                mid = meeting_id_for(body, iso, index)
                if legistar_has(mid, kind, doc_names):
                    continue
                mdir = MEETINGS_DIR / mid
                if mid.startswith("osr-") and not (mdir / "meeting.json").exists():
                    mdir.mkdir(parents=True, exist_ok=True)
                    y, mo, d = iso.split("-")
                    (mdir / "meeting.json").write_text(json.dumps({
                        "body": body, "date": f"{int(mo)}/{int(d)}/{y}", "time": "",
                        "detail_url": None, "agenda_url": None, "minutes_url": None,
                        "id": mid, "source": "records.ci.oceanside.ca.us",
                    }, indent=2))
                    new_meetings += 1
                if mid.startswith("osr-"):
                    y, mo, d = iso.split("-")
                    state.setdefault("meetings", {}).setdefault(mid, {
                        "body": body, "date": f"{int(mo)}/{int(d)}/{y}", "minutes_url": None,
                        "fetched": datetime.now().isoformat(),
                    })
                pdf = DOCS_DIR / f"{mid}-r{blobid}-{kind}.pdf"
                if pdf.exists():
                    continue
                if download_pdf(url, pdf):
                    extract_text(pdf)
                    new_docs += 1
                    print(f"  {body} {iso} {kind}: {title[:60]}")
                time.sleep(0.5)
        print(f"{body}: done")

    print(f"\nRecords site: {new_docs} new documents, {new_meetings} new meetings "
          f"since {start.isoformat()}")
    if searched and not found:
        # Every search came back empty: the site changed shape, not a quiet year.
        raise RuntimeError("records site: every archive search returned no rows")
    return new_docs


def main():
    parser = argparse.ArgumentParser(description="Oceanside commission documents (records site)")
    sub = parser.add_subparsers(dest="command")
    p = sub.add_parser("fetch")
    p.add_argument("--years", type=int, default=1)
    args = parser.parse_args()
    if args.command != "fetch":
        parser.print_help()
        sys.exit(0)
    # Standalone run: keep oceanside.py's state and doc index in step.
    from civic_utils import rebuild_doc_index
    state_file = DATA_DIR / "state.json"
    state = json.loads(state_file.read_text()) if state_file.exists() else {"meetings": {}}
    fetch(args.years, state)
    state_file.write_text(json.dumps(state, indent=2, default=str))
    rebuild_doc_index("oceanside", state, DOCS_DIR)


if __name__ == "__main__":
    main()
