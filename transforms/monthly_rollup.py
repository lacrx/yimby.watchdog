#!/usr/bin/env python3
"""
Roll up all data sources into independent monthly digests.

Each month is self-contained — rebuilds only when its inputs change.
Content-hashes all source data per month; any change (new record, updated
extraction, new permit, new intel item) triggers a rebuild for that month only.

Data sources:
  1. Meeting records  — data/structured/meetings/*.json (merged per-meeting)
  2. Building permits — data/{agency}/permits/*-permits-*.jsonl
  3. Intel feed       — data/intel/intel-*.json

Usage:
    python monthly_rollup.py                # build stale months
    python monthly_rollup.py --force        # rebuild all months
    python monthly_rollup.py --month 2026-03  # rebuild specific month
    python monthly_rollup.py --stats        # show monthly digest stats

Output: data/structured/monthly/{YYYY-MM}.json + monthly-digests.jsonl
"""

import argparse
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from civic_utils import load_agencies, agency_data_dir, permit_jsonl_files

DATA_DIR = REPO_ROOT / "data"
STRUCTURED_DIR = DATA_DIR / "structured"
MERGED_DIR = STRUCTURED_DIR / "meetings"
MONTHLY_DIR = STRUCTURED_DIR / "monthly"
MONTHLY_JSONL = STRUCTURED_DIR / "monthly-digests.jsonl"
INTEL_DIR = DATA_DIR / "intel"

HOUSING_PERMIT_TYPES = {
    "BLD SFD OR DUPLEX", "BLD MULTI FAMILY", "BLD ACCESSORY DWELLING",
}

HOUSING_PLANNING_TYPES = {
    "DEVELOPMENT PLAN", "DENSITY BONUS APPLICATION", "SPECIFIC PLAN",
    "ZONE AMENDMENT", "GENERAL PLAN AMEND", "TENTATIVE PARCEL MAP",
}

PROJECTS_FILE = STRUCTURED_DIR / "permit-projects.json"

# Maps non-canonical agency names in meeting records to canonical agencies.yaml names.
# Joint bodies fold into the first (primary) city listed.
AGENCY_ALIASES = {
    "Carlsbad": "City of Carlsbad",
    "Carlsbad Municipal Water District": "City of Carlsbad",
    "Carlsbad Municipal Water District / City of Carlsbad": "City of Carlsbad",
    "City of Oceanside / City of Carlsbad": "City of Oceanside",
    "City of Oceanside / City of Carlsbad (Joint Powers)": "City of Oceanside",
    "Del Mar": "City of Del Mar",
    "del_mar": "City of Del Mar",
    "Encinitas": "City of Encinitas",
    "Encinitas Ranch Golf Authority": "City of Encinitas",
    "San Dieguito Water District": "City of Encinitas",
    "San Dieguito Water District / City of Encinitas": "City of Encinitas",
    "Encina Wastewater Authority": "City of Encinitas",
    "Buena Vista Lagoon": "City of Carlsbad",
    "Escondido": "City of Escondido",
    "escondido": "City of Escondido",
    "NCTD": "North County Transit District",
    "San Diego Community Power": "County of San Diego",
    "Unknown (Mayor Ehlers referenced)": "Unknown",
}


def _canonical_agency(name):
    """Resolve an agency name to its canonical form."""
    return AGENCY_ALIASES.get(name, name)


def parse_date_to_month(date_str):
    """Parse M/D/YYYY or YYYY-MM-DD to YYYY-MM. Returns None on failure."""
    if not date_str:
        return None
    if "/" in date_str:
        parts = date_str.split("/")
        if len(parts) == 3:
            try:
                return f"{int(parts[2]):04d}-{int(parts[0]):02d}"
            except ValueError:
                return None
    elif "-" in date_str and len(date_str) >= 7:
        return date_str[:7]
    return None


def content_hash(data):
    """Stable hash of serialized data for change detection."""
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()[:16]


# ── Source loaders ──

def load_meetings_by_month():
    """Load merged per-meeting records, grouped by month."""
    by_month = defaultdict(list)
    if not MERGED_DIR.exists():
        return by_month
    for jf in sorted(MERGED_DIR.glob("*.json")):
        try:
            r = json.loads(jf.read_text())
            month = parse_date_to_month(r.get("date", ""))
            if month:
                by_month[month].append(r)
        except (json.JSONDecodeError, Exception):
            continue
    return by_month


def load_permits_by_month():
    """Load building permits from all agencies, grouped by month. Only housing-relevant types."""
    by_month = defaultdict(list)
    agencies = load_agencies(enabled_only=True)
    for slug, cfg in agencies.items():
        if "permits" not in cfg:
            continue
        for pf in permit_jsonl_files(slug, "permits"):
            try:
                with open(pf) as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        r = json.loads(line)
                        ptype = r.get("type", "")
                        if ptype not in HOUSING_PERMIT_TYPES:
                            continue
                        month = parse_date_to_month(r.get("applied", ""))
                        if month:
                            by_month[month].append(r)
            except (json.JSONDecodeError, Exception):
                continue
    return by_month


def _load_permits_by_date_field(date_field):
    """Load housing permits grouped by a specific date field (applied/approved/issued)."""
    by_month = defaultdict(list)
    agencies = load_agencies(enabled_only=True)
    for slug, cfg in agencies.items():
        if "permits" not in cfg:
            continue
        for pf in permit_jsonl_files(slug, "permits"):
            try:
                with open(pf) as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        r = json.loads(line)
                        ptype = r.get("type", "")
                        if ptype not in HOUSING_PERMIT_TYPES:
                            continue
                        month = parse_date_to_month(r.get(date_field, ""))
                        if month:
                            by_month[month].append(r)
            except (json.JSONDecodeError, Exception):
                continue
    return by_month


def load_permits_approved_by_month():
    return _load_permits_by_date_field("approved")


def load_permits_issued_by_month():
    return _load_permits_by_date_field("issued")


def load_planning_by_month():
    """Load planning projects from all agencies, grouped by month. Only housing-relevant types."""
    by_month = defaultdict(list)
    agencies = load_agencies(enabled_only=True)
    for slug, cfg in agencies.items():
        if "permits" not in cfg:
            continue
        for pf in permit_jsonl_files(slug, "projects"):
            try:
                with open(pf) as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        r = json.loads(line)
                        ptype = (r.get("type") or "").upper()
                        if not any(ht in ptype for ht in HOUSING_PLANNING_TYPES):
                            continue
                        month = parse_date_to_month(r.get("applied", ""))
                        if month:
                            by_month[month].append(r)
            except (json.JSONDecodeError, Exception):
                continue
    return by_month


def load_intel_by_month():
    """Load intel feed items, grouped by month."""
    by_month = defaultdict(list)
    for inf in sorted(INTEL_DIR.glob("intel-*.json")):
        try:
            items = json.loads(inf.read_text())
            if not isinstance(items, list):
                continue
            for item in items:
                pub = item.get("published", "")
                month = None
                # Try parsing RFC 2822 date
                for fmt in ("%a, %d %b %Y %H:%M:%S %z", "%Y-%m-%d"):
                    try:
                        dt = datetime.strptime(pub.strip(), fmt)
                        month = dt.strftime("%Y-%m")
                        break
                    except ValueError:
                        continue
                if not month:
                    # Fall back to filename date: intel-YYYY-MM-DD.json
                    match = re.search(r"intel-(\d{4}-\d{2})", inf.name)
                    if match:
                        month = match.group(1)
                if month:
                    by_month[month].append(item)
        except (json.JSONDecodeError, Exception):
            continue
    return by_month


# ── Merge logic ──

def deduplicate(items):
    """Deduplicate a list of strings or dicts."""
    seen = set()
    result = []
    for item in items:
        key = item.lower().strip() if isinstance(item, str) else json.dumps(item, sort_keys=True)
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result


def load_projects():
    """Load permit projects index. Returns dict: permit_no → project record."""
    if not PROJECTS_FILE.exists():
        return {}, []
    try:
        data = json.loads(PROJECTS_FILE.read_text())
        projects = data.get("projects", [])
        index = {}
        for proj in projects:
            for pno in proj.get("permits", []):
                index[pno] = proj
        return index, projects
    except (json.JSONDecodeError, Exception):
        return {}, []


def summarize_permits(permits):
    """Summarize permits into counts by type and status."""
    by_type = Counter()
    by_status = Counter()
    total_units = 0
    for p in permits:
        by_type[p.get("type", "unknown")] += 1
        by_status[p.get("status", "unknown")] += 1
        desc = p.get("description", "").upper()
        units = 1
        match = re.search(r"(\d+)\s*(?:UNIT|DU|DWELLING)", desc)
        if match:
            units = int(match.group(1))
        total_units += units
    return {
        "total": len(permits),
        "estimated_units": total_units,
        "by_type": dict(by_type.most_common()),
        "by_status": dict(by_status.most_common()),
    }


def _empty_municipality_bucket():
    return {
        "meeting_count": 0,
        "substantive_count": 0,
        "bodies": set(),
        "votes": [],
        "housing_items": [],
        "fiscal_items": [],
        "legal_flags": [],
        "council_positions": [],
        "public_comments": [],
        "key_quotes": [],
    }


def _finalize_municipality(bucket):
    """Convert sets to sorted lists and deduplicate."""
    return {
        "meeting_count": bucket["meeting_count"],
        "substantive_count": bucket["substantive_count"],
        "bodies": sorted(bucket["bodies"]),
        "votes": bucket["votes"],
        "housing_items": bucket["housing_items"],
        "fiscal_items": bucket["fiscal_items"],
        "legal_flags": deduplicate(bucket["legal_flags"]),
        "council_positions": bucket["council_positions"],
        "public_comments": deduplicate(bucket["public_comments"]),
        "key_quotes": deduplicate(bucket["key_quotes"]),
    }


def merge_month(month, meetings, permits, intel, project_index=None, planning=None,
                permits_approved=None, permits_issued=None):
    """Merge all data sources for a month into one digest."""
    bodies = set()
    agencies = set()
    all_votes = []
    all_housing = []
    all_fiscal = []
    all_legal = []
    all_positions = []
    all_comments = []
    all_quotes = []
    substantive_count = 0

    by_municipality = defaultdict(_empty_municipality_bucket)

    for r in meetings:
        body = r.get("body", "")
        agency = _canonical_agency(r.get("agency", "Unknown"))
        if body:
            bodies.add(body)
        if agency:
            agencies.add(agency)

        muni = by_municipality[agency]
        muni["meeting_count"] += 1
        if body:
            muni["bodies"].add(body)

        if r.get("procedural_only"):
            continue
        substantive_count += 1
        muni["substantive_count"] += 1

        votes = r.get("votes", [])
        housing = r.get("housing_items", [])
        fiscal = r.get("fiscal_items", [])
        legal = r.get("legal_flags", [])
        positions = r.get("council_positions", [])
        comments = r.get("public_comments", [])
        quotes = r.get("key_quotes", [])

        all_votes.extend(votes)
        all_housing.extend(housing)
        all_fiscal.extend(fiscal)
        all_legal.extend(legal)
        all_positions.extend(positions)
        all_comments.extend(comments)
        all_quotes.extend(quotes)

        muni["votes"].extend(votes)
        muni["housing_items"].extend(housing)
        muni["fiscal_items"].extend(fiscal)
        muni["legal_flags"].extend(legal)
        muni["council_positions"].extend(positions)
        muni["public_comments"].extend(comments)
        muni["key_quotes"].extend(quotes)

    digest = {
        "month": month,
        "meeting_count": len(meetings),
        "substantive_count": substantive_count,
        "bodies": sorted(bodies),
        "agencies": sorted(agencies),
        "by_municipality": {
            name: _finalize_municipality(bucket)
            for name, bucket in sorted(by_municipality.items())
        },
        "activity_summary": {
            "meetings_with_votes": sum(1 for r in meetings if r.get("votes")),
            "meetings_with_housing": sum(1 for r in meetings if r.get("housing_items")),
            "total_votes": len(all_votes),
            "total_housing_items": len(all_housing),
            "total_legal_flags": len(all_legal),
        },
        "votes": all_votes,
        "housing_items": all_housing,
        "fiscal_items": all_fiscal,
        "legal_flags": deduplicate(all_legal),
        "council_positions": all_positions,
        "public_comments": deduplicate(all_comments),
        "key_quotes": deduplicate(all_quotes),
    }

    if permits:
        permit_summary = summarize_permits(permits)
        if project_index:
            active_projects = {}
            for p in permits:
                proj = project_index.get(p.get("permit_no"))
                if proj and proj["project_id"] not in active_projects:
                    entry = {
                        "project_name": proj["project_name"],
                        "estimated_units": proj["estimated_units"],
                        "permits_this_month": 0,
                    }
                    if proj.get("owner") and proj.get("source") != "type_aggregate":
                        entry["owner"] = proj["owner"]
                    active_projects[proj["project_id"]] = entry
                if proj:
                    active_projects[proj["project_id"]]["permits_this_month"] += 1
            if active_projects:
                permit_summary["projects"] = sorted(
                    active_projects.values(),
                    key=lambda x: x["permits_this_month"],
                    reverse=True,
                )
        digest["permits"] = permit_summary

    if permits_approved:
        digest["permits_approved"] = summarize_permits(permits_approved)

    if permits_issued:
        digest["permits_issued"] = summarize_permits(permits_issued)

    if intel:
        digest["intel"] = [
            {
                "source": i.get("source", ""),
                "title": i.get("title", ""),
                "url": i.get("url", ""),
                "relevance_score": i.get("relevance_score", 0),
            }
            for i in intel
        ]

    if planning:
        digest["planning_projects"] = {
            "total": len(planning),
            "by_type": dict(Counter(p.get("type", "") for p in planning).most_common()),
            "projects": [
                {"project_no": p.get("project_no", ""), "type": p.get("type", ""),
                 "description": (p.get("description") or "")[:100],
                 "address": p.get("address", "")}
                for p in planning
            ],
        }

    # Source fingerprint for change detection
    digest["_source_hash"] = content_hash({
        "meetings": [(r.get("meeting_id"), r.get("source_count")) for r in meetings],
        "permits": len(permits),
        "permits_approved": len(permits_approved or []),
        "permits_issued": len(permits_issued or []),
        "planning": len(planning or []),
        "intel": len(intel),
        "meeting_content": content_hash(meetings),
    })

    return digest


# ── Commands ──

def rebuild_combined():
    """Rebuild the combined monthly digests JSONL."""
    digests = []
    for jf in sorted(MONTHLY_DIR.glob("*.json")):
        try:
            digests.append(json.loads(jf.read_text()))
        except Exception:
            continue

    with open(MONTHLY_JSONL, "w") as f:
        for d in digests:
            f.write(json.dumps(d, default=str) + "\n")

    print(f"Combined: {len(digests)} monthly digests → {MONTHLY_JSONL}")
    return len(digests)


def cmd_rollup(args):
    """Build monthly digests from all data sources."""
    MONTHLY_DIR.mkdir(parents=True, exist_ok=True)

    meetings_by_month = load_meetings_by_month()
    permits_by_month = load_permits_by_month()
    approved_by_month = load_permits_approved_by_month()
    issued_by_month = load_permits_issued_by_month()
    planning_by_month = load_planning_by_month()
    intel_by_month = load_intel_by_month()
    project_index, _ = load_projects()

    all_months = sorted(set(
        list(meetings_by_month.keys()) +
        list(permits_by_month.keys()) +
        list(approved_by_month.keys()) +
        list(issued_by_month.keys()) +
        list(planning_by_month.keys()) +
        list(intel_by_month.keys())
    ))

    m_count = sum(len(v) for v in meetings_by_month.values())
    p_count = sum(len(v) for v in permits_by_month.values())
    a_count = sum(len(v) for v in approved_by_month.values())
    is_count = sum(len(v) for v in issued_by_month.values())
    pl_count = sum(len(v) for v in planning_by_month.values())
    i_count = sum(len(v) for v in intel_by_month.values())
    proj_str = f", {len(project_index)} permit→project mappings" if project_index else ""
    print(f"Loaded {m_count} meetings, {p_count} filed/{a_count} approved/{is_count} issued permits, {pl_count} planning, {i_count} intel across {len(all_months)} months{proj_str}")

    if args.month:
        if args.month not in all_months:
            print(f"No data for {args.month}")
            return
        all_months = [args.month]

    max_rebuilds = 0 if (args.force or args.month) else args.max_rebuilds
    built = 0
    skipped = 0
    deferred = 0

    for month in all_months:
        meetings = meetings_by_month.get(month, [])
        permits = permits_by_month.get(month, [])
        p_approved = approved_by_month.get(month, [])
        p_issued = issued_by_month.get(month, [])
        planning = planning_by_month.get(month, [])
        intel = intel_by_month.get(month, [])

        digest = merge_month(month, meetings, permits, intel, project_index, planning,
                             p_approved, p_issued)

        out_path = MONTHLY_DIR / f"{month}.json"
        if out_path.exists() and not args.force and not args.month:
            existing = json.loads(out_path.read_text())
            if existing.get("_source_hash") == digest["_source_hash"]:
                skipped += 1
                continue

        if max_rebuilds and built >= max_rebuilds:
            deferred += 1
            continue

        out_path.write_text(json.dumps(digest, indent=2, default=str))
        built += 1

        activity = digest["activity_summary"]
        counts = f" ({activity['total_votes']}v {activity['total_housing_items']}h)"

        parts = [f"{digest['substantive_count']} meetings"]
        if permits:
            parts.append(f"{digest['permits']['total']} filed")
        if p_approved:
            parts.append(f"{len(p_approved)} approved")
        if p_issued:
            parts.append(f"{len(p_issued)} issued")
        if planning:
            parts.append(f"{len(planning)} planning")
        if intel:
            parts.append(f"{len(intel)} intel")

        print(f"  {month}: {' + '.join(parts)}{counts}")

    deferred_str = f", deferred {deferred}" if deferred else ""
    print(f"\nBuilt {built}, skipped {skipped} (unchanged){deferred_str}")

    if built > 0:
        rebuild_combined()


def cmd_stats(args):
    """Show monthly digest statistics."""
    MONTHLY_DIR.mkdir(parents=True, exist_ok=True)

    digests = sorted(MONTHLY_DIR.glob("*.json"))
    if not digests:
        print("No monthly digests found. Run monthly_rollup.py first.")
        return

    total_votes = 0
    total_housing = 0
    total_legal = 0
    total_meetings = 0
    total_filed = 0
    total_approved = 0
    total_issued = 0
    total_planning = 0

    print(f"{'Month':8s} {'Mtgs':>5s} {'Votes':>6s} {'Housing':>8s} {'Filed':>6s} {'Appvd':>6s} {'Issued':>7s} {'Plan':>6s}")
    print("-" * 62)

    for df in digests:
        d = json.loads(df.read_text())
        votes = len(d.get("votes", []))
        housing = len(d.get("housing_items", []))
        legal = len(d.get("legal_flags", []))
        meetings = d.get("meeting_count", d.get("record_count", 0))
        filed = d.get("permits", {}).get("total", 0)
        approved = d.get("permits_approved", {}).get("total", 0)
        issued = d.get("permits_issued", {}).get("total", 0)
        planning = d.get("planning_projects", {}).get("total", 0)

        total_votes += votes
        total_housing += housing
        total_legal += legal
        total_meetings += meetings
        total_filed += filed
        total_approved += approved
        total_issued += issued
        total_planning += planning

        print(f"{d['month']:8s} {meetings:5d} {votes:6d} {housing:8d} {filed:6d} {approved:6d} {issued:7d} {planning:6d}")

    print("-" * 62)
    print(f"{'TOTAL':8s} {total_meetings:5d} {total_votes:6d} {total_housing:8d} {total_filed:6d} {total_approved:6d} {total_issued:7d} {total_planning:6d}")
    print(f"\n{len(digests)} monthly digests")


def main():
    parser = argparse.ArgumentParser(description="Build monthly digests from all data sources")
    parser.add_argument("--force", action="store_true", help="Rebuild all months")
    parser.add_argument("--month", help="Rebuild specific month (YYYY-MM)")
    parser.add_argument("--stats", action="store_true", help="Show monthly stats")
    # Default unlimited: a full pass over every month takes ~2s, and a cap of 1
    # left recent months stale for weeks behind a queue of old ones.
    parser.add_argument("--max-rebuilds", type=int, default=0,
                        help="Max months to rebuild per run (0=unlimited, the default)")
    parser.add_argument("--check", action="store_true", help="List months needing rebuild")

    args = parser.parse_args()

    if args.stats:
        cmd_stats(args)
    elif args.check:
        # Quick check: compute hashes and compare
        MONTHLY_DIR.mkdir(parents=True, exist_ok=True)
        meetings_by_month = load_meetings_by_month()
        permits_by_month = load_permits_by_month()
        approved_by_month = load_permits_approved_by_month()
        issued_by_month = load_permits_issued_by_month()
        planning_by_month = load_planning_by_month()
        intel_by_month = load_intel_by_month()
        project_index, _ = load_projects()
        all_months = sorted(set(
            list(meetings_by_month.keys()) +
            list(permits_by_month.keys()) +
            list(approved_by_month.keys()) +
            list(issued_by_month.keys()) +
            list(planning_by_month.keys()) +
            list(intel_by_month.keys())
        ))
        stale = []
        for month in all_months:
            digest = merge_month(
                month,
                meetings_by_month.get(month, []),
                permits_by_month.get(month, []),
                intel_by_month.get(month, []),
                project_index,
                planning_by_month.get(month, []),
                approved_by_month.get(month, []),
                issued_by_month.get(month, []),
            )
            out_path = MONTHLY_DIR / f"{month}.json"
            if not out_path.exists():
                stale.append((month, "missing"))
            else:
                existing = json.loads(out_path.read_text())
                if existing.get("_source_hash") != digest["_source_hash"]:
                    stale.append((month, "changed"))
        if stale:
            print(f"{len(stale)} months need rebuild:")
            for month, reason in stale:
                print(f"  {month}: {reason}")
        else:
            print("All months up to date.")
    else:
        cmd_rollup(args)


if __name__ == "__main__":
    main()
