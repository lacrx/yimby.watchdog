#!/usr/bin/env python3
"""
San Diego's Hyland OnBase Agenda Online: every Council and committee meeting.

Granicus holds San Diego's video and captions, but its agenda pages are only
published for City Council; committee clips say "This agenda is not currently
published". The documents live in two OnBase Agenda Online sites:

  211agendaonlinecouncil  City Council, Closed Session, Housing Authority, PFFA (2009 on)
  211agendaonlinecomm     the Council committees (Sept 2017 on)

Each meeting has an agenda, often minutes and a results summary, and per agenda
item a list of attachments (staff reports, resolutions, presentations). All are
PDFs served by a plain GET on Documents/ViewDocument.

Meetings are `obcc-<id>` (council site) and `obcm-<id>` (committee site).
Documents are `<mid>-agenda.pdf`, `-minutes.pdf`, `-summary.pdf` and
`<mid>-p<publishId>-<name>.pdf`, in the agency's documents dir.

Granicus clips are joined to their OnBase meeting by `same_meeting` on the clip
row (meeting_merge unions the two): Council clips redirect to their OnBase
meeting id; committee clips are matched by date and body words.

Called from granicus.py for an agency with an `onbase:` block (see
agencies.yaml). Search results stop at about 70 meetings, so it searches one
month at a time: the recent months every run, then older months, newest first.
state["onbase"][site]["backfilled_to"] is the oldest month done.

Two passes. First the meeting's own records (agenda, minutes, results summary)
for every month, with at most RECORDS_SHARE of the budget. Then item attachments,
newest meeting first across both sites, with what is left. Until 2026-12-21 one
pass did both, and a recent Council meeting's ~220 attachments spent the budget
before any older month was searched: after two runs backfilled_to was still
unset and only 30 meetings were on disk.
"""

import argparse
import json
import re
import sys
import time
from datetime import date, datetime, timedelta
from html import unescape
from pathlib import Path
from urllib.parse import unquote, urlparse, parse_qs

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
from bs4 import BeautifulSoup

from civic_utils import (
    agency_data_dir, download_pdf, extract_text, load_json, nofile_marker, save_json,
    safe_filename, USER_AGENT, unwatched,
)
from lib import http

HOST = "https://sandiego.hylandcloud.com"
SITES = {
    # site: (meeting id prefix, first month with meetings, measured 2026-12-20)
    "211agendaonlinecouncil": ("obcc", "2009-01"),
    "211agendaonlinecomm": ("obcm", "2017-09"),
}
RECENT_DAYS = 120   # re-searched every run: minutes post weeks after a meeting
ITEMS_FINAL_DAYS = 7
# Runs a meeting stays queued while an attachment fails. At night the site answers
# some downloads with its "internal error" page and serves them fine by day; until
# 2026-12-31 a meeting was marked done anyway, and 33 attachments were never retried.
ITEMS_MAX_RETRIES = 5
ERROR_PAGE = "<title>Error - OnBase Agenda Online</title>"
RECORDS_SHARE = 0.6  # of the budget, at most, for the records pass
SEARCH_SPLIT = 60   # a month returning this many rows may be truncated: split it
# Rows that are not a body's meeting record: letters from the public compiled
# into one PDF, often hundreds of pages, and nothing the city decided.
SKIP_TITLE = re.compile(r"public comment", re.I)
# Boilerplate attached to every item (the internal sign-off routing sheet), and
# the public's letters compiled per item, as with SKIP_TITLE.
SKIP_ATTACHMENT = re.compile(r"^final approval log|public comment", re.I)
DOC_TYPES = {"agenda": 1, "minutes": 2, "summary": 3}
_PDF_EXT = re.compile(r"(\.pdf)+$", re.I)
LINK_IDS = {"lnkMeetingAgenda": "agenda", "lnkMinutes": "minutes", "lnkMeetingSummary": "summary"}
_TITLE = re.compile(r"^View \w+ for (.*) on (\d{1,2}/\d{1,2}/\d{4})(?: (\d{1,2}:\d{2}):\d{2} ([AP]M))?$")


def parse_search(html):
    """Meetings on a Meetings/Search result page:
    [{"id", "name", "body", "date" (YYYY-MM-DD), "time", "docs": [kind, ...]}]."""
    soup = BeautifulSoup(html, "lxml")
    out = {}
    for a in soup.find_all("a", id=re.compile(r"^lnk(MeetingAgenda|Minutes|MeetingSummary)_\d+$")):
        prefix, num = a["id"].rsplit("_", 1)
        kind = LINK_IDS[prefix]
        m = out.get(num)
        if m is None:
            title = unescape(a.get("title", "")).strip()
            t = _TITLE.match(re.sub(r"\s+", " ", title))
            if not t:
                continue
            col = a.find_parent("div", class_="six")
            prev = col.find_previous_sibling("div") if col else None
            name = re.sub(r"\s+", " ", prev.get_text(" ", strip=True)) if prev else ""
            full = t.group(1)
            body = full[len(name):].strip() if name and full.startswith(name) else full
            mo, d, y = t.group(2).split("/")
            m = out[num] = {
                "id": num, "name": name or full, "body": body or full,
                "date": f"{y}-{int(mo):02d}-{int(d):02d}",
                "time": f"{t.group(3)} {t.group(4)}" if t.group(3) else "",
                "docs": [],
            }
        if kind not in m["docs"]:
            m["docs"].append(kind)
    return list(out.values())


def parse_items(html):
    """Agenda item ids on a ViewMeetingAgenda page, in order, once each."""
    return list(dict.fromkeys(re.findall(r"loadAgendaItem\((\d+)\)", html)))


def parse_attachments(html):
    """[(publishId, name)] from a ViewMeetingAgendaItem page."""
    out = []
    for a in BeautifulSoup(html, "lxml").find_all("a", href=re.compile(r"/Documents/DownloadFile/", re.I)):
        q = parse_qs(urlparse(a["href"]).query)
        pid = (q.get("publishId") or [""])[0]
        name = a.get_text(" ", strip=True) or unquote(urlparse(a["href"]).path.rsplit("/", 1)[-1])
        if pid and not SKIP_ATTACHMENT.match(name):
            out.append((pid, name))
    return list(dict.fromkeys(out))


def months_back(newest, oldest):
    """(first day, last day) of each month from `newest` back to `oldest`, inclusive."""
    y, m = newest.year, newest.month
    while (y, m) >= (oldest.year, oldest.month):
        start = date(y, m, 1)
        end = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1))
        yield start, end
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)


class Site:
    def __init__(self, site, session):
        self.site, self.base = site, f"{HOST}/{site}"
        self.prefix = SITES[site][0]
        self.s = session

    def get(self, path, **params):
        r = self.s.get(f"{self.base}/{path}", params=params, timeout=90)
        r.raise_for_status()
        time.sleep(0.3)
        # At night the site answers some pages with its error page as a 200. Read as
        # a page with no items, it marked 42 meetings done with no attachments.
        if ERROR_PAGE in r.text[:2000]:
            raise RuntimeError(f"OnBase error page for {path}")
        return r.text

    def search(self, start, end):
        rows = parse_search(self.get(
            "Meetings/Search", dropid=11, mtids="",
            dropsv=start.strftime("%m/%d/%Y"), dropev=end.strftime("%m/%d/%Y")))
        if len(rows) >= SEARCH_SPLIT and (end - start).days > 1:
            mid = start + (end - start) // 2
            seen = {}
            for r in self.search(start, mid) + self.search(mid + timedelta(days=1), end):
                seen[r["id"]] = r
            rows = list(seen.values())
        return rows

    def doc_url(self, meeting_id, doc_type, item_id=0, publish_id=0):
        # The path segment is a file name the server ignores, and one with "&" in it
        # answers 400 even encoded, so it is always the same.
        return (f"{self.base}/Documents/ViewDocument/document.pdf?meetingId={meeting_id}"
                f"&documentType={doc_type}&itemId={item_id}&publishId={publish_id}&isSection=false")


def fetch_meeting(site, row, slug, docs_dir, meetings_dir, state, deadline=float("inf"),
                  attachments_since="", items=True):
    """Write one meeting's row and download its documents. Returns documents added.

    With items=False only the agenda, minutes and summary; attachments wait for
    fetch_items. Stops at `deadline` without marking the items done, so the next
    run resumes.
    """
    mid = f"{site.prefix}-{row['id']}"
    y, mo, d = row["date"].split("-")
    us_date = f"{mo}/{d}/{y}"
    mf = meetings_dir / mid / "meeting.json"
    if not mf.exists():
        mf.parent.mkdir(parents=True, exist_ok=True)
        save_json(mf, {
            "body": row["body"], "title": row["name"], "date": us_date, "time": row["time"],
            "agenda_url": f"{site.base}/Meetings/ViewMeeting?id={row['id']}&doctype=1",
            "id": mid, "source": "onbase", "agency": slug,
        })
    entry = state.setdefault("meetings", {}).setdefault(mid, {})
    entry.update({"title": row["name"], "body": row["body"], "date": us_date})
    if unwatched(slug, row["body"]):
        entry["items_done"] = True  # listed, never downloaded
        return 0
    added = 0
    for kind in row["docs"]:
        dest = docs_dir / f"{mid}-{kind}.pdf"
        if not dest.exists() and download_pdf(site.doc_url(row["id"], DOC_TYPES[kind]), dest):
            extract_text(dest)
            added += 1
    entry["fetched"] = datetime.now().isoformat(timespec="seconds")
    if items:
        added += fetch_items(site, row["id"], row["date"], docs_dir, entry, deadline, attachments_since)
    return added


def fetch_items(site, row_id, row_date, docs_dir, entry, deadline=float("inf"), attachments_since=""):
    """Download one meeting's item attachments. Returns documents added."""
    mid = f"{site.prefix}-{row_id}"
    row = {"id": row_id, "date": row_date}
    added = failed = 0
    if not entry.get("items_done") and row["date"] >= attachments_since:
        complete = True
        for item in parse_items(site.get("Meetings/ViewMeetingAgenda", meetingId=row["id"], type="agenda")):
            if time.time() > deadline:
                complete = False
                break
            page = site.get("Meetings/ViewMeetingAgendaItem", meetingId=row["id"], itemId=item,
                            isSection="false", type="agenda")
            for pid, name in parse_attachments(page):
                label = safe_filename(_PDF_EXT.sub("", name), 60)
                dest = docs_dir / f"{mid}-p{pid}-{label}.pdf"
                if dest.exists():
                    continue
                if download_pdf(site.doc_url(row["id"], 1, item, pid), dest):
                    extract_text(dest)
                    added += 1
                elif not nofile_marker(dest).exists():
                    failed += 1  # a marker means the source has no file: settled
        # Attachments post with the agenda; a week after the meeting they are final.
        # Re-walking every recent meeting's item pages each night took half the budget.
        if complete and row["date"] < (date.today() - timedelta(days=ITEMS_FINAL_DAYS)).isoformat():
            tries = entry.get("items_retries", 0)
            if failed and tries < ITEMS_MAX_RETRIES:
                entry["items_retries"] = tries + 1
            else:
                entry["items_done"] = True
                if failed:
                    print(f"  {mid}: {failed} attachments still failing after "
                          f"{ITEMS_MAX_RETRIES} retries; giving up", flush=True)
    return added


def items_queue(state, prefixes, attachments_since, slug="san_diego"):
    """[(iso date, prefix, OnBase id)] of meetings whose attachments are not done, newest
    first. Meetings of unwatched bodies are left out."""
    out = []
    for mid, e in (state.get("meetings") or {}).items():
        prefix, _, num = mid.partition("-")
        if prefix not in prefixes or not num.isdigit() or not isinstance(e, dict) or e.get("items_done"):
            continue
        if unwatched(slug, e.get("body")):
            continue
        try:
            mo, d, y = str(e.get("date") or "").split("/")
            iso = f"{int(y):04d}-{int(mo):02d}-{int(d):02d}"
        except ValueError:
            continue
        if iso >= attachments_since:
            out.append((iso, prefix, num))
    return sorted(out, reverse=True)


def fetch(slug, cfg, state, deadline):
    """Fetch every OnBase site in cfg['onbase']['sites'] until `deadline` (epoch seconds).
    Returns (meetings seen, documents added)."""
    data_dir = agency_data_dir(slug)
    docs_dir, meetings_dir = data_dir / "documents", data_dir / "meetings"
    docs_dir.mkdir(parents=True, exist_ok=True)
    session = http.session()
    session.headers["User-Agent"] = USER_AGENT
    today = date.today()
    floor_cfg = str(cfg.get("history_start") or "2009-01-01")[:7]
    # Item attachments run ~50 PDFs and ~30 MB a Council meeting; before this date
    # only the agenda, minutes and results summary are kept.
    attachments_since = str(cfg["onbase"].get("attachments_since") or "")
    seen = added = searched = found = 0
    names = cfg["onbase"].get("sites", list(SITES))
    records_deadline = time.time() + max(0, deadline - time.time()) * RECORDS_SHARE
    for i, name in enumerate(names):
        # Each site gets an even share of what is left, so the council site's
        # 17-year backfill cannot starve the committee site.
        site_deadline = time.time() + max(0, records_deadline - time.time()) / (len(names) - i)
        site = Site(name, session)
        st = state.setdefault("onbase", {}).setdefault(name, {})
        floor = max(SITES[name][1], floor_cfg)
        floor_d = date(int(floor[:4]), int(floor[5:7]), 1)
        recent_from = today - timedelta(days=RECENT_DAYS)
        done_to = st.get("backfilled_to")
        months = list(months_back(today + timedelta(days=31), recent_from))
        older_from = (date(int(done_to[:4]), int(done_to[5:7]), 1) - timedelta(days=1)
                      if done_to else recent_from)
        months += [m for m in months_back(older_from, floor_d) if m[0] < months[-1][0]]
        out_of_time = False
        for start, end in months:
            try:
                rows = site.search(start, end)
            except RuntimeError as e:
                # Stop here so backfilled_to cannot pass a month that was never read.
                print(f"  {name}: {e}; searching again next run", flush=True)
                break
            searched += 1
            found += len(rows)
            for row in rows:
                if time.time() > site_deadline:
                    out_of_time = True
                    break
                if SKIP_TITLE.search(row["name"]):
                    continue
                n = fetch_meeting(site, row, slug, docs_dir, meetings_dir, state, site_deadline,
                                  attachments_since, items=False)
                seen += 1
                added += n
                if n:
                    print(f"  {row['date']} {row['name'][:60]}: {n} docs")
            if out_of_time:
                print(f"  {name}: time budget spent; backfilled to {st.get('backfilled_to')}")
                break
            # A whole month is done. The recent months are redone every run anyway.
            if start < recent_from and start.strftime("%Y-%m") < (st.get("backfilled_to") or "9999"):
                st["backfilled_to"] = start.strftime("%Y-%m")
    # Attachments with the rest of the budget, newest meeting first on either site.
    sites = {SITES[n][0]: Site(n, session) for n in names}
    items_left = 0
    for iso, prefix, num in items_queue(state, set(sites), attachments_since, slug):
        if time.time() > deadline:
            items_left += 1
            continue
        entry = state["meetings"][f"{prefix}-{num}"]
        try:
            n = fetch_items(sites[prefix], num, iso, docs_dir, entry, deadline, attachments_since)
        except Exception as e:  # one meeting's bad item page must not end the pass
            print(f"  {prefix}-{num} attachments: {type(e).__name__}: {e}")
            continue
        added += n
        if n:
            print(f"  {iso} {prefix}-{num}: {n} attachments")
    if items_left:
        print(f"  attachments: {items_left} meetings left for the next run")
    link_clips(meetings_dir, cfg.get("base_url", ""), session)
    print(f"OnBase: {seen} meetings checked, {added} documents added")
    if searched and not found:
        raise RuntimeError("onbase: every meeting search returned no rows")
    return seen, added


# ── Joining Granicus clips to OnBase meetings ──

_WORDS = re.compile(r"[a-z]+")
_STOP = {"committee", "meeting", "special", "adjourned", "and", "the", "of", "on", "agenda",
         "revised", "regular", "city", "council", "minutes", "actions"}


def _words(text):
    return set(_WORDS.findall((text or "").lower())) - _STOP


def match_committee(clip, candidates):
    """The OnBase committee meeting id for a Granicus committee clip, or None.

    `candidates` are (mid, meeting) committee rows on the clip's date. The best
    shared-word overlap with the clip body wins; a lone candidate wins outright.
    """
    if len(candidates) == 1:
        return candidates[0][0]
    cw = _words(clip.get("body")) | _words(clip.get("title"))
    scored = sorted(((len(cw & (_words(m.get("body")) | _words(m.get("title")))), mid)
                     for mid, m in candidates), reverse=True)
    if scored and scored[0][0] and (len(scored) == 1 or scored[0][0] > scored[1][0]):
        return scored[0][1]
    return None


def link_clips(meetings_dir, base_url, session):
    """Set same_meeting on Granicus clip rows that have no link yet."""
    rows = {}
    for mf in meetings_dir.glob("*/meeting.json"):
        m = load_json(mf)
        if isinstance(m, dict):
            rows[mf.parent.name] = (mf, m)
    by_date = {}
    for mid, (_, m) in rows.items():
        if mid.startswith(("obcc-", "obcm-")):
            by_date.setdefault((mid[:4], m.get("date")), []).append((mid, m))
    linked = 0
    for mid, (mf, m) in rows.items():
        if not mid.startswith("clip-") or m.get("same_meeting") or m.get("same_meeting_checked"):
            continue
        target = None
        link = m.get("agenda_url") or ""
        if "view_id=3&" in link and base_url:
            # Council clips redirect to OnBase's ViewMeeting?id=<n>. Only asked once
            # OnBase rows for that day exist, so the backfill costs one request a clip.
            if not by_date.get(("obcc", m.get("date"))):
                continue
            try:
                r = session.get(link, allow_redirects=False, timeout=30)
                loc = r.headers.get("Location", "")
                got = re.search(r"ViewMeeting\?id=(\d+)", loc)
                if got and f"obcc-{got.group(1)}" in rows:
                    target = f"obcc-{got.group(1)}"
                elif r.status_code < 400 and not got:
                    m["same_meeting_checked"] = True
            except Exception as e:
                print(f"  link {mid}: {e}")
        else:
            target = match_committee(m, by_date.get(("obcm", m.get("date")), []))
        if target:
            m["same_meeting"] = target
            m.pop("same_meeting_checked", None)
            linked += 1
        if target or m.get("same_meeting_checked"):
            save_json(mf, m)
    if linked:
        print(f"  linked {linked} Granicus clips to their OnBase meeting")


def main():
    p = argparse.ArgumentParser(description="San Diego OnBase Agenda Online")
    sub = p.add_subparsers(dest="command")
    f = sub.add_parser("fetch")
    f.add_argument("--agency", default="san_diego")
    f.add_argument("--max-seconds", type=int, default=1200)
    args = p.parse_args()
    if args.command != "fetch":
        p.print_help()
        return
    from civic_utils import load_agencies, rebuild_doc_index
    cfg = load_agencies(enabled_only=False)[args.agency]
    data_dir = agency_data_dir(args.agency)
    state_file = data_dir / "state.json"
    state = load_json(state_file) or {"meetings": {}}
    try:
        fetch(args.agency, cfg, state, time.time() + args.max_seconds)
    finally:
        save_json(state_file, state)
        rebuild_doc_index(args.agency, state, data_dir / "documents")


if __name__ == "__main__":
    main()
