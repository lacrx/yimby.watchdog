#!/usr/bin/env python3
"""
City of San Diego community planning groups (CPGs) and their Community Planners
Committee (CPC).

The groups are private, Council-recognized advisory bodies. Most send their
agendas and minutes to the city, which posts them on one Drupal page per group,
in the same year-heading / date-link layout as the Planning Commission pages, so
sd_planning.parse_page reads them. The index page lists the groups. Two groups
post on their own sites instead: Pacific Beach (pbplanning.org, WordPress) and
Peninsula (pcpb.net, files named yymmdd...).

Minutes are read back to history_start, because they hold the votes. Agendas and
other files are read for the last recent_days only: they are 60% of the files
and seldom record a vote. Adjournment and cancellation notices are skipped.

Meetings are `cpg-<group>-<yyyymmdd>`, body the group's name. Documents are
`<meeting id>-<kind>-<file stem>.pdf`.

Usage:
    python sd_cpg.py fetch [--max-seconds N]
"""

import argparse
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlparse, unquote

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "scrapers"))
from bs4 import BeautifulSoup

import civic_utils
from civic_utils import (
    agency_data_dir, download_pdf, extract_text, load_json, save_json, safe_filename,
    USER_AGENT,
)
from lib import http
import sd_planning

SITE = "https://www.sandiego.gov"
INDEX = SITE + "/planning/community-plans/cpg/agendas"
CPC = ("cpc", "Community Planners Committee",
       SITE + "/planning/community-plans/community-planners-committee")
PACIFIC_BEACH = ["https://www.pbplanning.org/upcoming-events/minutes/",
                 "https://www.pbplanning.org/upcoming-events/agendas/",
                 "https://www.pbplanning.org/"]
PENINSULA = "https://pcpb.net/agendas.html"
# Group pages on the index: /planning/community/profiles/<slug>/agendas or
# /planning/community-plans/<slug>/planning-group.
_GROUP_HREF = re.compile(r"/planning/(?:community/profiles/([a-z-]+)/agendas"
                         r"|community-plans/([a-z-]+)/planning-group)/?$")
# The groups with their own site; their city page is empty or a stub.
OWN_SITE = {"pacificbeach", "peninsula"}
SKIP = re.compile(r"adjourn|cancel+ed|cancellation|postpone", re.I)


def kind_of(text):
    t = text.lower()
    if re.search(r"minute|mins(?![a-z])", t):  # Peninsula: "261015BoardMins"
        return "minutes"
    if "agenda" in t:
        return "agenda"
    return "other"


def parse_index(html):
    """[(group slug, group name, page url)] from the city's CPG index, in page order."""
    soup = BeautifulSoup(html, "lxml")
    out, seen = [], set()
    for a in soup.find_all("a", href=True):
        url = urljoin(SITE, a["href"])
        m = _GROUP_HREF.search(urlparse(url).path)
        if not m:
            continue
        slug = (m.group(1) or m.group(2)).replace("-", "")
        name = a.get_text(" ", strip=True)
        if slug in seen or not name:
            continue
        seen.add(slug)
        out.append((slug, name, url))
    return out


_MDY = re.compile(r"(?<!\d)(\d{1,2})[-_.](\d{1,2})[-_.](\d{4}|\d{2})(?!\d)")


def _iso(y, mo, d):
    y = int(y)
    y += 2000 if y < 100 else 0
    try:
        return date(y, int(mo), int(d)).isoformat()
    except ValueError:
        return None


def parse_pacific_beach(html, page_url):
    """[(YYYY-MM-DD, pdf url, text)] from a pbplanning.org page. The link text
    ("PBPG Minutes July 13, 2022", "PBPG-DraftMinutes-2_11_2026") wins over the
    file name, which the group sometimes reuses from another month."""
    soup = BeautifulSoup(html, "lxml")
    out, seen = [], set()
    for a in soup.find_all("a", href=True):
        url = urljoin(page_url, a["href"])
        if not urlparse(url).path.lower().endswith(".pdf") or url in seen:
            continue
        text = a.get_text(" ", strip=True)
        if not text or text.lower() == "download":
            continue
        stem = unquote(Path(urlparse(url).path).stem)
        iso = None
        m = re.search(rf"({sd_planning._MONTHS})\.?\s+(\d{{1,2}}),?\s+(\d{{4}})", text, re.I)
        if m:
            iso = sd_planning._date(m.group(0), None)
        for src in (text, stem):
            if iso:
                break
            m = _MDY.search(src)
            if m:
                iso = _iso(m.group(3), m.group(1), m.group(2))
        if iso:
            seen.add(url)
            out.append((iso, url, f"{text} {stem}"))
    return out


_PCPB = re.compile(r"^agendas/(\d{2})(\d{2})(\d{2})", re.I)


def parse_peninsula(html, page_url=PENINSULA):
    """[(YYYY-MM-DD, pdf url, text)] from pcpb.net/agendas.html, whose board files
    are agendas/<yymmdd><what>.pdf ("261015Board_Agenda", "261015BoardMins")."""
    soup = BeautifulSoup(html, "lxml")
    out, seen = [], set()
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        rel = re.sub(r"^https?://(www\.)?pcpb\.net/", "", href)
        m = _PCPB.match(rel)
        if not m or not rel.lower().endswith(".pdf"):
            continue
        url = urljoin(page_url, rel)
        iso = _iso(*m.groups())
        if not iso or url in seen:
            continue
        seen.add(url)
        out.append((iso, url, unquote(Path(rel).stem)))
    return out


def select(rows, minutes_since, others_since):
    """Rows to fetch, newest first: minutes from minutes_since, the rest from
    others_since; notices of adjournment or cancellation never."""
    keep = []
    for iso, url, text, kind in rows:
        if SKIP.search(text) or SKIP.search(url):
            continue
        if iso < (minutes_since if kind == "minutes" else others_since):
            continue
        keep.append((iso, url, text, kind))
    keep.sort(key=lambda r: r[0], reverse=True)
    return keep


def list_documents(session):
    """[(group slug, group name, iso, url, text, kind)] across every group, and
    the number of group pages that failed."""
    r = session.get(INDEX, timeout=90)
    r.raise_for_status()
    groups = parse_index(r.text)
    if len(groups) < 30:
        raise RuntimeError(f"sd_cpg: index lists {len(groups)} groups, expected about 42")
    pages = [(s, n, u, "city") for s, n, u in groups if s not in OWN_SITE]
    pages.append(CPC + ("city",))
    pages += [("pacificbeach", "Pacific Beach", u, "pb") for u in PACIFIC_BEACH]
    pages.append(("peninsula", "Peninsula", PENINSULA, "pcpb"))
    out, failed = [], []
    for slug, name, url, how in pages:
        try:
            resp = session.get(url, timeout=90)
            resp.raise_for_status()
        except Exception as e:
            print(f"  {name}: {type(e).__name__}: {e}")
            failed.append(name)
            continue
        if how == "city":
            got = sd_planning.parse_page(resp.text, "x", url)
        elif how == "pb":
            got = parse_pacific_beach(resp.text, url)
        else:
            got = parse_peninsula(resp.text, url)
        # The kind comes from the link text and file name, never the folder:
        # Peninsula keeps every file, letters included, under agendas/.
        out += [(slug, name, iso, u, t, kind_of(f"{t} {Path(urlparse(u).path).name}"))
                for iso, u, t in got]
        time.sleep(0.3)
    return out, failed


def fetch(slug, cfg, state, deadline, today=None):
    """Download new CPG documents until `deadline`. Returns documents added."""
    today = today or date.today()
    minutes_since = str(cfg.get("history_start") or "2020-01-01")
    others_since = (today - timedelta(days=int(cfg.get("recent_days", 90)))).isoformat()
    data_dir = agency_data_dir(slug)
    docs_dir, meetings_dir = data_dir / "documents", data_dir / "meetings"
    docs_dir.mkdir(parents=True, exist_ok=True)
    session = http.session()
    session.headers["User-Agent"] = USER_AGENT
    listed, failed = list_documents(session)
    names = {}
    rows_by_group = {}
    for g, name, iso, url, text, kind in listed:
        names[g] = name
        rows_by_group.setdefault(g, []).append((iso, url, text, kind))
    todo = []
    for g, rows in rows_by_group.items():
        todo += [(g,) + r for r in select(rows, minutes_since, others_since)]
    todo.sort(key=lambda r: r[1], reverse=True)  # newest first under the time budget
    added = 0
    for g, iso, url, text, kind in todo:
        if time.time() > deadline:
            print("  CPG: time budget spent; resumes next run")
            break
        mid = f"cpg-{g}-{iso.replace('-', '')}"
        y, mo, d = iso.split("-")
        us = f"{mo}/{d}/{y}"
        body = names[g] if g == CPC[0] else f"{names[g]} Planning Group"
        mf = meetings_dir / mid / "meeting.json"
        if not mf.exists():
            mf.parent.mkdir(parents=True, exist_ok=True)
            save_json(mf, {"body": body, "title": f"{body} - {us}", "date": us, "time": "",
                           "agenda_url": None, "detail_url": url, "id": mid,
                           "source": urlparse(url).netloc, "agency": slug})
        state.setdefault("meetings", {}).setdefault(mid, {"body": body, "date": us,
                                                           "title": f"{body} - {us}"})
        stem = safe_filename(unquote(Path(urlparse(url).path).stem), 60)
        dest = docs_dir / f"{mid}-{kind}-{stem}.pdf"
        if dest.exists():
            continue
        if download_pdf(url, dest, dead_link_ok=True):
            extract_text(dest)
            added += 1
            print(f"  {body} {iso} {kind}: {text[:50]}")
        time.sleep(0.3)
    print(f"CPG: {len(listed)} documents listed, {len(todo)} in range, {added} new, "
          f"{len(failed)} pages failed")
    state["last_fetch"] = datetime.now().isoformat()
    if failed:
        civic_utils.log_failure(slug, f"{cfg.get('name', slug)} fetch", platform="sd_cpg",
                                url=INDEX, msg=f"{len(failed)} group pages failed: "
                                               f"{', '.join(failed)[:160]}")
    return added, failed


def main():
    p = argparse.ArgumentParser(description="San Diego community planning groups")
    sub = p.add_subparsers(dest="command")
    f = sub.add_parser("fetch")
    f.add_argument("--agency", default="sd_cpg")
    f.add_argument("--max-seconds", type=int, default=0,
                   help="time budget; default max_seconds from agencies.yaml")
    args = p.parse_args()
    if args.command != "fetch":
        p.print_help()
        return
    from civic_utils import load_agencies, rebuild_doc_index, log_discovery
    cfg = load_agencies(enabled_only=False)[args.agency]
    data_dir = agency_data_dir(args.agency)
    state_file = data_dir / "state.json"
    state = load_json(state_file) or {"meetings": {}}
    budget = args.max_seconds or int(cfg.get("max_seconds", 1500))
    failed = []
    try:
        added, failed = fetch(args.agency, cfg, state, time.time() + budget)
        log_discovery(args.agency, meetings_new=0, docs_new=added)
    finally:
        save_json(state_file, state)
        rebuild_doc_index(args.agency, state, data_dir / "documents")
    # Most pages read: a few broken group pages are logged, not a failed phase.
    if len(failed) > 10:
        sys.exit(2)


if __name__ == "__main__":
    main()
