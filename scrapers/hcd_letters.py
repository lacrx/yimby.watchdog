#!/usr/bin/env python3
"""
HCD Housing Accountability Unit letters for the jurisdictions we watch.

HCD lists every technical assistance, inquiry, violation and findings letter
the HAU sends on its "Technical Assistance and Enforcement Letters Dashboard"
(https://www.hcd.ca.gov/hau/enforcement-letters). The page is a public Power BI
Gov report, and the report's own query endpoint answers a plain POST carrying
the report's public resource key: no browser, no sign-in (measured 2026-12-30).
One query returns the newest 500 letters, newest first, with case number, date,
jurisdiction, housing law, letter type and a link to the PDF.

The old intel-feed source for HCD was a page hash of
hcd.ca.gov/.../housing-element-implementation-and-apr. That URL went 404 and the
feed skipped it without a word, so no HCD letter reached the watchdog.

Each run:
  - queries the dashboard; a failed query or one with no rows is a failure
    (log_failure, exit 3), because a dashboard that suddenly lists nothing
    means HCD moved it, not that HCD stopped writing letters;
  - stores every letter it has not seen in data/hcd/letters.json;
  - downloads the PDF of every letter in the window, statewide, to
    data/hcd/letters/ (a letter already on disk is skipped);
  - adds an intel item (data/intel/intel-<today>.json), which monthly_rollup
    files under the letter's month, for each new letter to a jurisdiction in
    agencies.yaml (direct) and each new significant() letter elsewhere
    (pattern: HCD's reading of a law it will apply to our cities too).

Some rows carry no PDF ("Contact HCD for a copy of ..."). Those still become
intel items, linked to the dashboard.

Usage:
    python hcd_letters.py fetch
    python hcd_letters.py fetch --dry-run    # query and decode; write nothing
"""

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from civic_utils import DATA_DIR, download_pdf, load_agencies, log_failure  # noqa: E402
from lib import http  # noqa: E402

DASHBOARD_URL = "https://www.hcd.ca.gov/hau/enforcement-letters"
QUERY_URL = ("https://wabi-us-gov-iowa-api.analysis.usgovcloudapi.net"
             "/public/reports/querydata?synchronous=true")
RESOURCE_KEY = "049c27c4-70aa-45c0-8ebd-5a224d4b44ed"
DATASET_ID = "5b74754d-30f9-4464-b563-44ee27833da2"
REPORT_ID = "9e9a5bb8-4b72-425c-a5ff-8873837b17b1"
MODEL_ID = 971938
WINDOW = 500

HCD_DIR = DATA_DIR / "hcd"
STATE_FILE = HCD_DIR / "letters.json"
PDF_DIR = HCD_DIR / "letters"
INTEL_DIR = DATA_DIR / "intel"

# Our field name -> the dashboard column it reads. Order is the query's Select order.
COLUMNS = [
    ("case", "number_display_value"),
    ("date", "U_DATE_completed_display_value"),
    ("jurisdiction", "u_jurisdiction_1_display_value"),
    ("law", "u_hcd_authority_display_value"),
    ("type", "u_type_display_value"),
    ("title", "link_display_Value"),
    ("task", "task_effective_number_display_value"),
    ("url", "u_letter_url_display_value"),  # aggregated (Min): one URL per row
]


def _col(prop):
    return {"Column": {"Expression": {"SourceRef": {"Source": "s"}}, "Property": prop}}


def build_query():
    """The dashboard's letters-table query: newest WINDOW rows by letter date."""
    select = []
    for name, prop in COLUMNS:
        if name == "url":
            select.append({"Aggregation": {"Expression": _col(prop), "Function": 3},
                           "Name": f"Min(Source.{prop})"})
        else:
            select.append({**_col(prop), "Name": f"Source.{prop}"})
    keys = list(range(len(COLUMNS) - 1))
    query = {
        "Version": 2,
        "From": [{"Name": "s", "Entity": "Source", "Type": 0}],
        "Select": select,
        "OrderBy": [{"Direction": 2, "Expression": _col("U_DATE_completed_display_value")}],
    }
    binding = {
        "Primary": {"Groupings": [{"Projections": keys + [len(COLUMNS) - 1],
                                   "ShowItemsWithNoData": keys}]},
        "DataReduction": {"DataVolume": 3, "Primary": {"Window": {"Count": WINDOW}}},
        "SuppressedJoinPredicates": [len(COLUMNS) - 1],
        "Version": 1,
    }
    return {
        "version": "1.0.0",
        "queries": [{
            "Query": {"Commands": [{"SemanticQueryDataShapeCommand": {
                "Query": query, "Binding": binding}}]},
            "ApplicationContext": {"DatasetId": DATASET_ID,
                                   "Sources": [{"ReportId": REPORT_ID}]},
        }],
        "cancelQueries": [],
        "modelId": MODEL_ID,
    }


def decode(payload):
    """Rows of a Power BI querydata response, as dicts keyed by COLUMNS names.

    The response is compressed: each row lists only the values that changed
    ("C"), with bit i of "R" meaning column i repeats the previous row and bit i
    of "Ø" meaning it is null. A string column holds an index into its value
    dictionary ("DN"). Raises ValueError on a shape we do not know, so a changed
    dashboard is a loud failure rather than a quiet run with wrong fields.
    """
    try:
        ds = payload["results"][0]["result"]["data"]["dsr"]["DS"][0]
        rows = ds["PH"][0]["DM0"]
    except (KeyError, IndexError, TypeError) as e:
        raise ValueError(f"unexpected response shape: {e!r}") from e
    if not rows:
        return []
    schema = rows[0].get("S")
    if not schema or len(schema) != len(COLUMNS):
        raise ValueError(f"expected {len(COLUMNS)} columns, got {len(schema or [])}")
    dicts = ds.get("ValueDicts", {})
    names = [name for name, _ in COLUMNS]
    prev = [None] * len(schema)
    out = []
    for row in rows:
        repeat, null = row.get("R", 0), row.get("Ø", 0)
        values = iter(row.get("C", []))
        cur = []
        for i, col in enumerate(schema):
            if repeat >> i & 1:
                value = prev[i]
            elif null >> i & 1:
                value = None
            else:
                try:
                    value = next(values)
                except StopIteration:
                    raise ValueError("row has fewer values than its schema") from None
                if "DN" in col and isinstance(value, int):
                    value = dicts[col["DN"]][value]
            cur.append(value)
        prev = cur
        letter = dict(zip(names, cur))
        if isinstance(letter["date"], (int, float)):
            letter["date"] = datetime.fromtimestamp(
                letter["date"] / 1000, timezone.utc).date().isoformat()
        out.append(letter)
    return out


def watched_jurisdictions():
    """The names HCD uses for the agencies we watch: "City of Vista" -> "Vista",
    "County of San Diego" -> "San Diego County". Regional bodies (SANDAG, NCTD,
    the Coastal Commission) match nothing, which is right: HAU writes to cities
    and counties."""
    names = set()
    for agency in load_agencies().values():
        name = agency.get("name", "")
        if name.startswith("City of "):
            names.add(name[len("City of "):])
        elif name.startswith("County of "):
            names.add(name[len("County of "):] + " County")
    return names


# HCD's letters bind only the city they go to, but they are HCD's reading of a state
# law, and HCD applies it to every city. So a letter that states a reading is worth
# knowing wherever it went. These are those: findings, violations, decertifications,
# and any letter under a law other than ADU law or bare housing element law.
# Repeal requests and ADU ordinance findings repeat one template; their PDFs are
# kept, but they do not go to the intel feed.
SIGNIFICANT_TYPES = (
    "SB 79 Ordinance", "Notice of Violation", "Notice of Potential Violation",
    "Corrective Action", "Decertification", "Recertification", "Determination Letter",
)
SIGNIFICANT_LAWS = (
    "Housing Accountability Act", "Density Bonus", "SB 9 ", "SB 35 ", "SB 79 ",
    "Housing Crisis Act", "SB 684 ", "AB 2011 ", "AB 2097 ", "SB 4 ",
    "Permit Streamlining", "No Net Loss", "Affirmatively Further",
)
ROUTINE_TYPES = ("Repeal Request", "Substantially Compliant")


def significant(letter):
    """True for a letter outside our jurisdictions that still belongs in the intel feed."""
    kind, law = letter.get("type") or "", letter.get("law") or ""
    if any(t in kind for t in ROUTINE_TYPES):
        return False
    return any(t in kind for t in SIGNIFICANT_TYPES) or any(l in law for l in SIGNIFICANT_LAWS)


def letter_key(letter):
    # Case numbers repeat across letters (one case, several letters); task numbers do not.
    return letter.get("task") or f"{letter.get('case')}|{letter.get('date')}|{letter.get('type')}"


def pdf_name(letter):
    stem = re.sub(r"[^A-Za-z0-9_-]+", "-", f"{letter['date']}-{letter['jurisdiction']}-{letter_key(letter)}")
    return stem.strip("-").lower() + ".pdf"


def intel_item(letter, pdf_path=None, watched=True):
    title = f"HCD {letter['type']}: {letter['jurisdiction']} ({letter['law']})"
    return {
        "source": "HCD Enforcement Letters",
        "tier": "state",
        "title": title,
        "url": letter.get("url") or DASHBOARD_URL,
        "published": letter["date"],
        "hash": f"hcd-{letter_key(letter)}",
        # A letter to one of our cities is a direct hit; elsewhere it is the reading
        # HCD will apply to ours, scored like a relevant pattern hit.
        "detection": "direct" if watched else "pattern",
        "matched_keywords": [letter["jurisdiction"] if watched else letter["law"]],
        "relevance_score": 10 if watched else 6,
        "hcd_case": letter.get("case"),
        "pdf": str(pdf_path.relative_to(DATA_DIR)) if pdf_path else None,
    }


def query():
    resp = http.post(QUERY_URL, json=build_query(), timeout=60,
                     headers={"X-PowerBI-ResourceKey": RESOURCE_KEY})
    resp.raise_for_status()
    return resp.json()


def fail(msg, **fields):
    print(f"ERROR: hcd letters: {msg}", flush=True)
    log_failure("", "HCD letters", msg=msg, url=DASHBOARD_URL, **fields)
    return 3


def cmd_fetch(args):
    try:
        letters = decode(query())
    except Exception as e:
        return fail(f"dashboard query failed: {e}"[:300], exc_type=type(e).__name__)
    if not letters:
        return fail("dashboard query returned 0 letters")
    print(f"Dashboard: {len(letters)} letters, {letters[-1]['date']} to {letters[0]['date']}")

    state = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {"letters": {}}
    seen = state["letters"]
    new = [l for l in letters if letter_key(l) not in seen]
    if seen and len(new) == len(letters):
        # Every row is new: more than WINDOW letters since the last run, so some
        # fell out of the window unseen. Not data loss we can recover here; say so.
        print(f"WARNING: hcd letters: all {len(letters)} rows are new; older ones may be missed")
    watched = watched_jurisdictions()
    ours = [l for l in new if l.get("jurisdiction") in watched]
    elsewhere = [l for l in new if l.get("jurisdiction") not in watched and significant(l)]
    print(f"New: {len(new)} letters, {len(ours)} to watched jurisdictions, "
          f"{len(elsewhere)} significant elsewhere")
    for l in ours + elsewhere:
        print(f"  {l['date']} {l['jurisdiction']}: {l['type']} ({l['law']})")
    if args.dry_run:
        return 0

    # Every letter in the window gets its PDF, statewide. One already on disk costs a
    # stat, so this is a download only for a new letter or one that failed before.
    pdfs = {}
    for l in letters:
        if l.get("url"):
            PDF_DIR.mkdir(parents=True, exist_ok=True)
            path = PDF_DIR / pdf_name(l)
            # HCD's list is the listing: a 404 there is its stale link, not our failure.
            if download_pdf(l["url"], path, dead_link_ok=True):
                pdfs[letter_key(l)] = path

    items = [intel_item(l, pdfs.get(letter_key(l))) for l in ours]
    items += [intel_item(l, pdfs.get(letter_key(l)), watched=False) for l in elsewhere]

    if items:
        INTEL_DIR.mkdir(parents=True, exist_ok=True)
        out = INTEL_DIR / f"intel-{datetime.now():%Y-%m-%d}.json"
        existing = json.loads(out.read_text()) if out.exists() else []
        out.write_text(json.dumps(existing + items, indent=2, default=str))

    now = datetime.now().isoformat(timespec="seconds")
    for l in new:
        seen[letter_key(l)] = {**l, "first_seen": now}
    state["last_check"] = now
    HCD_DIR.mkdir(parents=True, exist_ok=True)
    part = STATE_FILE.with_name(STATE_FILE.name + ".part")
    part.write_text(json.dumps(state, indent=1))
    part.replace(STATE_FILE)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    return cmd_fetch(args)


if __name__ == "__main__":
    sys.exit(main())
