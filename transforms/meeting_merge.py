#!/usr/bin/env python3
"""
Merge per-document JSONL records into consolidated per-meeting records.

A single meeting may have sources arriving across multiple days:
  - Agenda (posted before meeting)
  - Minutes (posted days/weeks after)
  - Staff reports (posted with agenda)
  - Transcript (video posted days after, transcribed on next cron run)

This script merges all JSONL records sharing a meeting_id into one
consolidated record per meeting, using majority-vote for date and agency
selection. Tracks source counts to detect when new sources arrive.

Usage:
    python meeting_merge.py                # merge new/changed meetings
    python meeting_merge.py --force        # rebuild all merged records
    python meeting_merge.py --check        # list meetings with new sources since last merge
    python meeting_merge.py --stats        # show merge stats

Input:  data/structured/*.json (per-document records)
Output: data/structured/meetings/{meeting_id}.json (one per meeting)
        data/structured/meetings-combined.jsonl (all meetings, one per line)
        data/structured/meetings-state.json (source tracking)
"""

import argparse
import datetime as dt
import difflib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
from civic_utils import all_docs_dirs, all_meetings_dirs, normalize_date
from transforms import quote_links

DATA_DIR = REPO_ROOT / "data"
STRUCTURED_DIR = DATA_DIR / "structured"
MERGED_DIR = STRUCTURED_DIR / "meetings"
MERGED_JSONL = STRUCTURED_DIR / "meetings-combined.jsonl"
STATE_FILE = STRUCTURED_DIR / "meetings-state.json"
DOC_DATES_FILE = STRUCTURED_DIR / "document-dates.json"


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2, default=str))


def _norm_body(body):
    return re.sub(r"[^a-z0-9]+", " ", str(body or "").lower()).strip()


def load_meeting_dirs():
    """meeting id -> (agency slug, meeting.json dict) for every scraped meeting."""
    meetings = {}
    for mdir in all_meetings_dirs():
        slug = mdir.parent.name
        for d in mdir.iterdir():
            mf = d / "meeting.json"
            if not mf.is_file():
                continue
            try:
                m = json.loads(mf.read_text())
            except (json.JSONDecodeError, OSError):
                continue
            if isinstance(m, dict):
                meetings.setdefault(d.name, (slug, m))
    return meetings


def canonical_ids(meetings):
    """meeting id -> the id its records merge under.

    One meeting can be scraped as several: Granicus lists an event before its
    video clip (superseded_by), Swagit posts a meeting as several videos
    (same_day_role), Oceanside's records site and KOCT transcripts sit beside
    its Legistar rows. Each would become its own merged record and be counted
    twice. Join: superseded_by to its target; additional to its primary; then
    everything with the same agency, body and date, unless both carry a time
    and the times differ (two real sessions that day). The canonical id is the
    sorted-first of a group, so it is stable across runs.
    """
    parent = {mid: mid for mid in meetings}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        if a in parent and b in parent and \
                session_compatible(session_key(meetings[a][1]), session_key(meetings[b][1])):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[max(ra, rb)] = min(ra, rb)

    groups = defaultdict(list)
    for mid, (slug, m) in meetings.items():
        if m.get("superseded_by"):
            union(mid, m["superseded_by"])
        if m.get("same_meeting"):
            # San Diego: a Granicus clip (video) and its OnBase meeting (documents).
            # Not superseded_by: the clip stays live so its captions are fetched.
            union(mid, m["same_meeting"])
        if m.get("same_day_role") == "additional":
            for other in m.get("same_day_meetings") or []:
                if meetings.get(other, (None, {}))[1].get("same_day_role") == "primary":
                    union(mid, other)
        d = normalize_date(str(m.get("date") or "").strip())
        if d:
            groups[(slug, _norm_body(m.get("body")), d)].append(mid)

    for ids in groups.values():
        keys = {mid: session_key(meetings[mid][1]) for mid in ids}
        if all(session_compatible(keys[a], keys[b]) for a in ids for b in ids):
            for other in ids[1:]:
                union(ids[0], other)
        else:
            # Several sessions that day: join only rows naming the same one.
            # A row that names no session cannot be placed, so it stays alone.
            same = defaultdict(list)
            for mid in ids:
                if keys[mid] != ("", ""):
                    same[keys[mid]].append(mid)
            for v in same.values():
                for other in v[1:]:
                    union(v[0], other)

    return {mid: find(mid) for mid in meetings}


_TIME_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s*m\b", re.IGNORECASE)
_KIND_RE = re.compile(r"\b(special|regular|closed|workshop|joint|adjourned)\b", re.IGNORECASE)


def session_key(m):
    """(kind, time) naming which session of the day a meeting row is.

    Granicus titles carry both ("Special City Council Meeting - 4:00 p.m.");
    Legistar rows carry a time field. Either part may be empty.
    """
    text = f"{m.get('time') or ''} {m.get('title') or ''} {m.get('body') or ''}"
    t = _TIME_RE.search(text)
    when = ""
    if t:
        h = int(t.group(1)) % 12 + (12 if t.group(3).lower() == "p" else 0)
        when = f"{h:02d}:{t.group(2) or '00'}"
    kinds = sorted({k.lower() for k in _KIND_RE.findall(text)})
    return ("+".join(kinds), when)


def session_compatible(a, b):
    """Same session unless both name a kind, or both a time, and they differ."""
    return all(not x or not y or x == y for x, y in zip(a, b))


def record_meeting_id(record, known_ids, filename=""):
    """The meeting a record's source file belongs to, else the model's meeting_id.

    The extraction model writes meeting_id itself and in about a quarter of
    records invents one ("carlsbad-cc-2025-12-09" for
    cb-city-council-20251209-agenda), splitting a meeting across records. The
    filename is the scraper's ground truth: '<meeting id>-<doc name>'.
    """
    src = str(record.get("_source") or filename or "")
    stem = re.sub(r"\.(txt|json)$", "", src).replace("-transcript", "")
    best = None
    for mid in _prefixes(stem):
        if mid in known_ids:
            best = mid
    return best or str(record.get("meeting_id") or "")


def _prefixes(stem):
    """stem and each prefix of it ending before a '-', shortest first."""
    parts = stem.split("-")
    return ["-".join(parts[:i]) for i in range(1, len(parts) + 1)]


def collect_records_by_meeting(meetings=None):
    """Group all per-document records by the meeting they belong to."""
    if meetings is None:
        meetings = load_meeting_dirs()
    canon = canonical_ids(meetings)
    by_meeting = defaultdict(list)

    for jf in sorted(STRUCTURED_DIR.glob("*.json")):
        if jf.name in ("extraction-state.json", "meetings-state.json"):
            continue
        try:
            record = json.loads(jf.read_text())
        except (json.JSONDecodeError, OSError):
            continue
        if not isinstance(record, dict):
            continue
        mid = record_meeting_id(record, canon, jf.name)
        if mid:
            record["_file"] = jf.name
            by_meeting[canon.get(mid, mid)].append(record)

    return dict(by_meeting)


MONTH_NAMES = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}


def parse_document_date(text):
    """Extract a date from the first 1000 chars of a document's raw text.

    Returns ISO date string (YYYY-MM-DD) or None.
    """
    head = text[:1000]

    # "DATE:  August 5, 2020" (staff reports)
    m = re.search(r"DATE:\s*(\w+)\s+(\d{1,2}),?\s+(\d{4})", head)
    if m:
        month = MONTH_NAMES.get(m.group(1).lower())
        if month:
            return f"{m.group(3)}-{month:02d}-{int(m.group(2)):02d}"

    # "October 4, 2023" or "October 4 2023" (minutes, agendas)
    m = re.search(
        r"(January|February|March|April|May|June|July|August|September|October|November|December)"
        r"\s+(\d{1,2}),?\s+(\d{4})", head)
    if m:
        month = MONTH_NAMES.get(m.group(1).lower())
        if month:
            return f"{m.group(3)}-{month:02d}-{int(m.group(2)):02d}"

    # "12/18/2024" (slash dates)
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", head)
    if m:
        return f"{m.group(3)}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"

    # "2024-12-18" (ISO)
    m = re.search(r"(20\d{2})-(\d{2})-(\d{2})", head)
    if m:
        return m.group(0)

    return None


def scan_document_dates():
    """Scan all raw document text files and extract dates from content.

    Returns dict mapping filename stem to ISO date string.
    """
    dates = {}
    for docs_dir in all_docs_dirs():
        for f in docs_dir.glob("*.txt"):
            try:
                text = f.read_text(errors="replace")
                d = parse_document_date(text)
                if d:
                    dates[f.stem] = d
            except Exception:
                continue
    return dates


def load_document_dates():
    """Load cached document dates, scanning if cache doesn't exist."""
    if DOC_DATES_FILE.exists():
        return json.loads(DOC_DATES_FILE.read_text())
    dates = scan_document_dates()
    DOC_DATES_FILE.write_text(json.dumps(dates, indent=2, sort_keys=True))
    return dates


def parse_filename_year(filename):
    """Extract a year from a filename if it refers to a historical document.

    Returns the year as int if found and clearly refers to document origin
    (not a fiscal year, budget label, or project number), else None.
    """
    # Strip meeting_id prefix and item_id: "1355279-8043738-2023_10_04_Meeting_Minutes"
    parts = filename.split("-", 2)
    name = parts[2] if len(parts) > 2 else filename

    # YYYY_MM_DD or MM_DD_YYYY or MM_D_YYYY patterns (underscore-separated dates)
    m = re.search(r"(20\d{2})_(\d{1,2})_(\d{1,2})", name)
    if m:
        return int(m.group(1))
    m = re.search(r"(\d{1,2})_(\d{1,2})_(20\d{2})", name)
    if m:
        return int(m.group(3))

    # "MM_DD_YYYY" with hyphens: "10-04-2023"
    m = re.search(r"(\d{1,2})-(\d{1,2})-(20\d{2})", name)
    if m:
        return int(m.group(3))

    # Ordinance/resolution numbers: "Ordinance_No__21_OR" or "Resolution_No__23_"
    # Two-digit year prefix before _OR, _D, _P (ordinance/directive/policy markers)
    m = re.search(r"No__(\d{2})_[A-Z]", name)
    if m:
        yy = int(m.group(1))
        if 19 <= yy <= 99:
            return 1900 + yy
        elif 0 <= yy <= 30:
            return 2000 + yy

    return None


def filename_date_matches(filename, meeting_date):
    """Check if a filename's embedded date is consistent with the meeting date.

    Returns True if no date found in filename, or if the year matches.
    Returns False only when a clear date mismatch is detected.
    """
    if not meeting_date:
        return True
    try:
        meeting_year = int(meeting_date[:4])
    except (ValueError, IndexError):
        return True

    file_year = parse_filename_year(filename)
    if file_year is None:
        return True

    return file_year == meeting_year


# "Resolution No. 2019-253 ...", "Ordinance 23-OR0749-1: ...", "Res. 2024-183R".
# The number carries the year it was adopted. OCR turns the O of "OR" into a
# zero ("23-0R0749-1"), so a leading 0 before the letters is allowed.
_NUMBERED_ACT = re.compile(
    r"^\s*(?:(?:City\s+)?Council\s+)?(?:Resolution|Ordinance|Res\.|Ord\.)\s*(?:No\.?\s*)?"
    r"(?:(\d{2})-0?[A-Z]{1,3}\d|((?:19|20)\d{2})-\d)",
    re.I,
)


def is_recap_vote(vote, meeting_date):
    """True when a vote was cast at an earlier meeting and only recounted here.

    Packets reprint old resolutions and staff reports recount old votes, and
    extraction records them as votes at this meeting: a 2026 Coastal Commission
    packet quoting Oceanside's 2023 density-cap resolution became a 2026 3-2
    vote by a member no longer on the council. Two signals:
      - the vote's own meeting_date (set by extraction) is earlier than the meeting
      - its item is a resolution/ordinance numbered two or more years before it
    """
    if not isinstance(vote, dict) or not meeting_date:
        return False
    cast = str(vote.get("meeting_date") or "")
    if re.match(r"\d{4}-\d{2}-\d{2}", cast) and cast < meeting_date[:10]:
        return True
    m = _NUMBERED_ACT.match(vote.get("item") or "")
    if m and meeting_date[:4].isdigit():
        year = 2000 + int(m.group(1)) if m.group(1) else int(m.group(2))
        return year <= int(meeting_date[:4]) - 2
    return False


_TALLY = re.compile(r"(\d+)\s*[-–]\s*(\d+)")
_ABSTAIN = re.compile(r"\d+\s*[-–]\s*\d+\s*[-–]\s*(\d+)")


def _counts_agree(clerk_vote, ht, ct):
    """Whether a heard count can be the clerk's count.

    A chair announcing "five yes, one abstain" is often extracted as "5-1".
    Oceanside's minutes put abstentions and absences together in the third
    number ("5-0-2": one abstain, one absent), so a heard count agrees when
    the ayes match and the extra noes fit inside that third number.
    """
    if not ht or not ct or ht == ct:
        return True
    m = _ABSTAIN.search(str(clerk_vote.get("result") or ""))
    return bool(m) and ht[0] == ct[0] and ct[1] <= ht[1] <= ct[1] + int(m.group(1))
_ITEM_NO = re.compile(r"\bitems?[\s-]*(?:no\.?\s*)?(\d{1,2}[a-z]?)(?:\s*(?:-|–|through|to)\s*(\d{1,2}))?", re.I)
_STOP = set("the and for with from that this approval approve adopt adoption resolution "
            "ordinance city council item items agreement amount".split())


def _tally(v):
    m = _TALLY.search(str(v.get("result") or ""))
    return (int(m.group(1)), int(m.group(2))) if m else None


def _item_numbers(v):
    """({item numbers}, is_consent) from "item-11", "Item No. 4", "items 3 through 10"."""
    text = f"{v.get('item_id') or ''} {v.get('item') or ''}"[:120]
    nums = set()
    for a, b in _ITEM_NO.findall(text):
        nums.add(a.lower())
        if b and a.isdigit() and int(a) < int(b) <= int(a) + 30:
            nums.update(str(n) for n in range(int(a), int(b) + 1))
    return nums, "consent" in text.lower()


def _words(v):
    return {w for w in re.findall(r"[a-z]{4,}", str(v.get("item") or "").lower()) if w not in _STOP}


def _same_item(a, b):
    na, ca = _item_numbers(a)
    nb, cb = _item_numbers(b)
    if ca and cb:
        return True  # one consent calendar a meeting
    if ca != cb:
        return False
    if na and nb:
        return bool(na & nb)
    wa, wb = _words(a), _words(b)
    return bool(wa and wb) and len(wa & wb) / min(len(wa), len(wb)) >= 0.5


# Who sat on a body when: the names in its own minutes near the meeting date.
ROSTER_DAYS = 180
ROSTER_MIN_MINUTES = 3  # fewer nearby minutes is too thin to call a name absent
NAME_RE = re.compile(r"[A-Z][\w.'-]+(?: [A-Z][\w.'-]+)*")


def _surnames(v):
    """Lower-case surnames in a vote's yes/no/abstain lists; non-names are skipped."""
    out = set()
    for k in ("yes", "no", "abstain"):
        for n in v.get(k) or []:
            n = str(n).strip()
            if NAME_RE.fullmatch(n):
                out.add(n.split()[-1].strip(".,").lower())
    return out


def build_roster_index(by_meeting):
    """{(agency, body): [(date, surnames)]} from clerk minutes, current votes only."""
    index = defaultdict(list)
    for records in by_meeting.values():
        for r in records:
            if r.get("doc_type") != "minutes" or r.get("_source_type") == "transcript":
                continue
            try:
                d = dt.date.fromisoformat(str(r.get("date") or "")[:10])
            except ValueError:
                continue
            names = set().union(*[_surnames(v) for v in r.get("votes") or []
                                  if isinstance(v, dict) and not v.get("meeting_date")])
            if names:
                index[(r.get("agency"), r.get("body"))].append((d, names))
    return dict(index)


def seated(index, agency, bodies, date):
    """Surnames seen voting on these bodies within ROSTER_DAYS of date, or None if too few minutes.

    All the bodies a meeting's records name are used: a Planning Commission
    meeting's records can also say "City Council".
    """
    try:
        d = dt.date.fromisoformat(str(date or "")[:10])
    except ValueError:
        return None
    near = [s for b in bodies for x, s in (index or {}).get((agency, b), [])
            if abs((x - d).days) <= ROSTER_DAYS]
    return set().union(*near) if len(near) >= ROSTER_MIN_MINUTES else None


def not_seated(v, roster):
    """Names in a heard vote that no one on the body near that date matches."""
    if not roster:
        return []
    return sorted(n for n in _surnames(v) if not difflib.get_close_matches(n, roster, 1, 0.8))


def logic_problems(v, seats, roster=None):
    """Reasons a heard vote cannot be right, from the count and who sat that day."""
    out = []
    off = not_seated(v, roster)
    if off:
        out.append("not seated then: " + ", ".join(off))
    t = _tally(v)
    if not t:
        return out
    ayes, noes = t
    if seats and ayes + noes > seats:
        out.append("count exceeds members voting")
    res = str(v.get("result") or "").lower()
    if (res.startswith(("approved", "passed", "adopted", "carried")) and ayes <= noes) or \
            (res.startswith("failed") and ayes > noes):
        out.append("result contradicts count")
    return out


def reconcile_votes(clerk, heard, has_minutes=None, disputes=True, roster=None):
    """Heard (transcript) votes that add something the clerk's record does not have.

    Automatic captions mishear counts and names, so the clerk's minutes are the
    record. A heard vote on an item the clerk recorded is not added a second
    time: it confirms the clerk's vote (`_heard: "agrees"`) or, when the counts
    differ, marks it (`_heard: "says 4-1"`). A heard vote the clerk did not
    record is kept, with `_unverified` reasons: "not in minutes" when the
    meeting has minutes (`has_minutes`; default: any clerk vote), and any
    count that cannot be right (more votes than the clerk recorded on any
    item that day, or "approved" on a losing count). Agreeing pairs are made
    first, so a stray heard vote that names a neighbouring item ("the item
    before Item 22") cannot take a clerk vote from the heard vote it agrees with.
    With `disputes=False` (clerk votes from packets and staff reports, which
    often reprint an advisory board's vote), only an agreeing count is a match.
    `roster` (surnames seated near that date, from `seated`) flags a heard vote
    that names someone not on the body then: another board's vote read aloud,
    or a misheard name.
    """
    # Absences lower a count, never raise it: the most the clerk recorded voting.
    seats = max((sum(t) for t in map(_tally, clerk) if t), default=0)
    heard = [v for v in heard if isinstance(v, dict)]
    taken, paired = set(), set()
    for agreeing in (True, False):
        if not agreeing and not disputes:
            break
        for j, v in enumerate(heard):
            if j in paired:
                continue
            ht = _tally(v)
            cands = [i for i, c in enumerate(clerk)
                     if i not in taken and isinstance(c, dict) and _same_item(c, v)
                     and _counts_agree(c, ht, _tally(c)) == agreeing]
            # A main motion and its amendment share an item number: equal counts first.
            match = next((i for i in cands if _tally(clerk[i]) == ht), cands[0] if cands else None)
            if match is None:
                continue
            taken.add(match)
            paired.add(j)
            clerk[match]["_heard"] = "agrees" if agreeing else f"says {ht[0]}-{ht[1]}"
    extra = []
    for j, v in enumerate(heard):
        if j in paired:
            continue
        reasons = list(v.get("_unverified") or [])
        minutes = bool(clerk) if has_minutes is None else has_minutes
        reasons += [r for r in ((["not in minutes"] if minutes else []) + logic_problems(v, seats, roster))
                    if r not in reasons]
        extra.append({**v, "_unverified": reasons} if reasons else v)
    return extra


def merge_records(meeting_id, records, doc_dates=None, roster_index=None):
    """Merge multiple document records into one consolidated meeting record.

    Historical attachments (old minutes, resolutions included as exhibits) are
    detected by date mismatch and excluded from votes/positions/quotes to avoid
    contaminating the meeting record with stale council member data.

    Date matching uses three signals (any mismatch triggers filtering):
      1. Record's extracted date vs meeting's majority-vote date
      2. Filename-embedded year vs meeting year
      3. Raw document text date (from first 1000 chars) vs meeting date
    """
    if doc_dates is None:
        doc_dates = {}
    all_votes = []
    heard_votes = []  # from a transcript; reconciled with the clerk's votes below
    minute_votes = []  # the clerk's own record, matched first
    all_housing = []
    all_fiscal = []
    all_legal = []
    all_positions = []
    all_comments = []
    all_quotes = []
    quote_link_list = []  # {quote, seconds, url}: where a transcript quote was said
    bodies = set()
    agencies = []
    doc_types = set()
    sources = []
    dates = []

    # First pass: determine the meeting's canonical date via majority vote
    for r in records:
        if r.get("date"):
            dates.append(r["date"])

    meeting_date = Counter(dates).most_common(1)[0][0] if dates else ""
    dates = []  # reset for second pass

    for r in records:
        if r.get("procedural_only") and len(records) > 1:
            continue

        record_date = r.get("date", "")
        record_file = r.get("_file", "")
        record_stem = record_file.replace(".json", "") if record_file else ""

        date_matches = (not record_date or not meeting_date or record_date == meeting_date) \
            and filename_date_matches(record_file, meeting_date)

        # Check raw document content date if available
        if date_matches and record_stem and meeting_date:
            doc_date = doc_dates.get(record_stem)
            if doc_date and doc_date[:4] != meeting_date[:4]:
                date_matches = False

        if r.get("body"):
            bodies.add(r["body"])
        if r.get("agency"):
            agencies.append(r["agency"])
        if record_date:
            dates.append(record_date)
        if r.get("doc_type"):
            doc_types.add(r["doc_type"])
        sources.append({
            "file": r.get("_file", r.get("_source", "")),
            "type": r.get("_source_type", r.get("doc_type", "")),
            "date_match": date_matches,
        })

        if date_matches:
            when = record_date or meeting_date
            votes = r.get("votes", [])
            recaps = [v for v in votes if is_recap_vote(v, when)]
            current = [v for v in votes if not is_recap_vote(v, when)]
            recap_ids = {v.get("item_id") for v in recaps if v.get("item_id")}
            if r.get("_source_type") == "transcript":
                heard_votes.extend(current)
            else:
                all_votes.extend(current)
                if r.get("doc_type") == "minutes":
                    minute_votes.extend(current)
            # A record whose every vote is a recap (a staff report recounting
            # an old decision) has no current vote for a position to rest on,
            # and its positions often carry no item_id to match.
            if recaps and not current:
                positions = []
            else:
                positions = [p for p in r.get("council_positions", [])
                             if not (isinstance(p, dict) and p.get("item_id") in recap_ids)]
            all_positions.extend(positions)
            all_quotes.extend(r.get("key_quotes", []))
            quote_link_list.extend(quote_links.links(r, DATA_DIR))

        # Housing, fiscal, legal always included — historical context is relevant
        all_housing.extend(r.get("housing_items", []))
        all_fiscal.extend(r.get("fiscal_items", []))
        all_legal.extend(r.get("legal_flags", []))
        all_comments.extend(r.get("public_comments", []))

    # Deduplicate — items may be strings or dicts
    def _dedup(items):
        seen = set()
        out = []
        for item in items:
            key = json.dumps(item, sort_keys=True) if isinstance(item, dict) else item
            if key not in seen:
                seen.add(key)
                out.append(item)
        return out

    all_legal = _dedup(all_legal)
    all_comments = _dedup(all_comments)
    all_quotes = _dedup(all_quotes)

    # Deduplicate votes by item_id (preferred) or item description
    seen_votes = set()
    deduped_votes = []
    # Match heard votes to the minutes first: a staff report's vote on the same item
    # is often the advisory board's ("6-0-0" by the Housing Commission), not this body's.
    others = [v for v in all_votes if not any(v is m for m in minute_votes)]
    agency_name = Counter(agencies).most_common(1)[0][0] if agencies else None
    roster = seated(roster_index, agency_name, sorted(bodies), meeting_date) if heard_votes else None
    heard_extra = reconcile_votes(minute_votes, heard_votes, has_minutes=bool(minute_votes),
                                  roster=roster)
    if others:
        heard_extra = reconcile_votes(others, heard_extra, has_minutes=bool(minute_votes), disputes=False)
    for v in all_votes + heard_extra:
        key = v.get("item_id") or v.get("item", "").lower().strip()[:80]
        if key and key not in seen_votes:
            seen_votes.add(key)
            deduped_votes.append(v)
        elif not key:
            deduped_votes.append(v)

    date = Counter(dates).most_common(1)[0][0] if dates else ""
    agency = Counter(agencies).most_common(1)[0][0] if agencies else "Unknown"

    return {
        "meeting_id": meeting_id,
        "date": date,
        "body": sorted(bodies)[0] if bodies else "Unknown",
        "agency": agency,
        "doc_types": sorted(doc_types),
        "source_count": len(records),
        "sources": sources,
        "votes": deduped_votes,
        "housing_items": all_housing,
        "fiscal_items": all_fiscal,
        "legal_flags": all_legal,
        "council_positions": all_positions,
        "public_comments": all_comments,
        "key_quotes": all_quotes,
        "key_quote_links": _dedup(quote_link_list),
        "fact_check": _sum_fact_checks(records),
        "procedural_only": len(all_votes) + len(heard_extra) == 0 and len(all_housing) == 0 and len(all_fiscal) == 0,
    }


def rebuild_combined():
    """Rebuild combined JSONL from merged meeting records."""
    records = []
    for jf in sorted(MERGED_DIR.glob("*.json")):
        try:
            records.append(json.loads(jf.read_text()))
        except Exception:
            continue

    records.sort(key=lambda r: r.get("date", ""))
    with open(MERGED_JSONL, "w") as f:
        for r in records:
            f.write(json.dumps(r, default=str) + "\n")

    print(f"Combined: {len(records)} meetings → {MERGED_JSONL}")
    return len(records)


def find_changed_meetings(by_meeting, state):
    """Find meetings where source count changed since last merge."""
    changed = []
    for mid, records in by_meeting.items():
        prev = state.get(mid, {})
        if "source_files" in prev:
            if prev["source_files"] != source_files(records):
                changed.append(mid)
        elif len(records) != prev.get("source_count", 0):
            changed.append(mid)
    return changed


def source_files(records):
    """Each source record file with its mtime, so a re-checked record re-merges."""
    out = []
    for r in records:
        name = r.get("_file", "")
        try:
            mtime = int((STRUCTURED_DIR / name).stat().st_mtime)
        except OSError:
            mtime = 0
        out.append(f"{name}@{mtime}")
    return sorted(out)


def prune_stale(by_meeting, state):
    """Delete merged records for ids no longer produced (regrouped or gone)."""
    removed = []
    for jf in MERGED_DIR.glob("*.json"):
        if jf.stem not in by_meeting:
            jf.unlink()
            removed.append(jf.stem)
    for mid in list(state):
        if mid not in by_meeting:
            del state[mid]
    return removed


def cmd_merge(args):
    """Merge per-document records into per-meeting records."""
    MERGED_DIR.mkdir(parents=True, exist_ok=True)

    by_meeting = collect_records_by_meeting()
    state = load_state()

    if not by_meeting:
        print("No structured records found.")
        return

    if args.meeting:
        to_merge = [mid for mid in args.meeting if mid in by_meeting]
    elif args.force:
        to_merge = list(by_meeting.keys())
    else:
        to_merge = find_changed_meetings(by_meeting, state)

    existing = len(list(MERGED_DIR.glob("*.json")))
    if existing and len(by_meeting) < existing / 2:
        # Half the meetings gone at once is a broken input (no meeting dirs
        # found, wrong data dir), not a regrouping: do not delete on it.
        raise SystemExit(f"Refusing to prune: {len(by_meeting)} meetings now vs "
                         f"{existing} merged records on disk")
    removed = [] if args.meeting else prune_stale(by_meeting, state)
    if removed:
        print(f"Removed {len(removed)} merged records now joined to another meeting")

    if not to_merge:
        save_state(state)
        if removed:
            rebuild_combined()
        print("All meetings up to date.")
        return

    print(f"Merging {len(to_merge)} meetings ({len(by_meeting)} total)")

    doc_dates = load_document_dates()
    print(f"  Document dates loaded: {len(doc_dates)} files")
    roster_index = build_roster_index(by_meeting)

    for mid in sorted(to_merge):
        records = by_meeting[mid]
        merged = merge_records(mid, records, doc_dates, roster_index)
        out_path = MERGED_DIR / f"{mid}.json"
        out_path.write_text(json.dumps(merged, indent=2, default=str))

        state[mid] = {
            "source_count": len(records),
            "source_files": source_files(records),
            "doc_types": merged["doc_types"],
        }

        types = ", ".join(merged["doc_types"])
        v = len(merged.get("votes", []))
        h = len(merged.get("housing_items", []))
        print(f"  {mid}: {len(records)} sources ({types}) → {v}v {h}h")

    save_state(state)
    rebuild_combined()

    # Report meetings that gained new sources (for prose re-summarization)
    gained = [mid for mid in to_merge if state.get(mid, {}).get("source_count", 0) > 1
              and mid in by_meeting and len(by_meeting[mid]) > state.get(mid, {}).get("prev_count", 0)]
    if gained:
        print(f"\n{len(gained)} meetings gained new sources since last merge")


def _sum_fact_checks(records):
    """Totals of the per-document fact checks (transforms/fact_check.py)."""
    total, unchecked = Counter(), 0
    for r in records:
        fc = r.get("fact_check")
        if isinstance(fc, dict):
            total.update({k: v for k, v in fc.items() if isinstance(v, int)})
        else:
            unchecked += 1
    out = dict(sorted(total.items()))
    out["unchecked_sources"] = unchecked
    return out


def cmd_check(args):
    """List meetings with new sources since last merge."""
    by_meeting = collect_records_by_meeting()
    state = load_state()
    changed = find_changed_meetings(by_meeting, state)

    if changed:
        print(f"{len(changed)} meetings need merge:")
        for mid in sorted(changed):
            prev = state.get(mid, {}).get("source_count", 0)
            now = len(by_meeting[mid])
            print(f"  {mid}: {prev} → {now} sources")
    else:
        print("All meetings up to date.")


def cmd_stats(args):
    """Show merge statistics."""
    MERGED_DIR.mkdir(parents=True, exist_ok=True)

    merged_files = list(MERGED_DIR.glob("*.json"))
    if not merged_files:
        print("No merged records. Run meeting_merge.py first.")
        return

    source_counts = defaultdict(int)
    multi_source = 0
    has_transcript = 0
    total_votes = 0
    total_housing = 0

    for jf in merged_files:
        try:
            r = json.loads(jf.read_text())
            sc = r.get("source_count", 1)
            source_counts[sc] += 1
            if sc > 1:
                multi_source += 1
            if "transcript" in r.get("doc_types", []):
                has_transcript += 1
            total_votes += len(r.get("votes", []))
            total_housing += len(r.get("housing_items", []))
        except Exception:
            continue

    print(f"Total merged meetings: {len(merged_files)}")
    print(f"Multi-source meetings: {multi_source}")
    print(f"Meetings with transcript: {has_transcript}")
    print(f"Total votes: {total_votes}")
    print(f"Total housing items: {total_housing}")
    print(f"\nSources per meeting:")
    for count in sorted(source_counts.keys()):
        print(f"  {count} source(s): {source_counts[count]} meetings")


def main():
    parser = argparse.ArgumentParser(description="Merge per-document records into per-meeting records")
    parser.add_argument("--force", action="store_true", help="Rebuild all merged records")
    parser.add_argument("--check", action="store_true", help="List meetings needing merge")
    parser.add_argument("--stats", action="store_true", help="Show merge statistics")
    parser.add_argument("--meeting", action="append", metavar="ID", help="Only merge these meeting IDs (repeatable)")
    parser.add_argument("--scan-dates", action="store_true", help="Rescan document dates from raw text files")

    args = parser.parse_args()

    if args.scan_dates:
        print("Scanning document dates from raw text...")
        dates = scan_document_dates()
        DOC_DATES_FILE.write_text(json.dumps(dates, indent=2, sort_keys=True))
        print(f"Scanned {len(dates)} document dates → {DOC_DATES_FILE}")
    elif args.stats:
        cmd_stats(args)
    elif args.check:
        cmd_check(args)
    else:
        cmd_merge(args)


if __name__ == "__main__":
    main()
