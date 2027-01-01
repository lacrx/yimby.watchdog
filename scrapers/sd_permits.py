#!/usr/bin/env python3
"""
City of San Diego development approvals from its open data portal (seshat.datasd.org).

The city publishes every approval (building, combination, demolition and the
discretionary permits) as approvals_created_<YYYY>_datasd.csv, refreshed daily,
for 2024 on; older years are only in one 680 MB all-years file, not fetched here.
Each row carries the dwelling units it adds by income level and its ADUs.

Written as data/<agency>/permits/seshat-permits-<YYYY>.jsonl in the canonical
permit fields (see arcgis_permits.CANONICAL_FIELDS) plus `units` and `adus`.
monthly_rollup counts only the housing types Oceanside's eTRAKiT uses, so a
building approval that adds homes gets the matching type by its units:
"BLD MULTI FAMILY" (3+), "BLD SFD OR DUPLEX" (1-2) or "BLD ACCESSORY DWELLING"
(ADUs only). Every other approval keeps its own type and is not counted there.

Usage:
    python sd_permits.py fetch [--agency san_diego] [--year 2026]
"""

import argparse
import csv
import io
import json
import sys
from datetime import date
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
from civic_utils import agency_data_dir, load_agencies, USER_AGENT
from lib import http

DEFAULT_BASE = "https://seshat.datasd.org/development_permits"
FIRST_YEAR = 2024  # the first per-year file (earlier years answer 403, checked 2026-12-20)
NEW_YEAR_GRACE_DAYS = 45  # how long into a year the new per-year file may be missing
BUILDING_TYPES = {"Building Permit", "Combination Building Permit"}
DU_COLS = ["APPROVAL_DU_EXTREMELY_LOW", "APPROVAL_DU_VERY_LOW", "APPROVAL_DU_LOW",
           "APPROVAL_DU_MODERATE", "APPROVAL_DU_ABOVE_MODERATE"]


def _num(v):
    try:
        return float(v or 0)
    except ValueError:
        return 0.0


def housing_type(approval_type, units, adus):
    """The monthly_rollup housing type for an approval, or None when it adds no home."""
    if approval_type not in BUILDING_TYPES:
        return None
    if units >= 3:
        return "BLD MULTI FAMILY"
    if units >= 1:
        return "BLD SFD OR DUPLEX"
    if adus >= 1:
        return "BLD ACCESSORY DWELLING"
    return None


def to_record(row):
    units = int(round(sum(_num(row.get(c)) for c in DU_COLS)))
    adus = int(round(_num(row.get("APPROVAL_ADU_TOTAL"))))
    raw = (row.get("APPROVAL_TYPE") or "").strip()
    ptype = housing_type(raw, units, adus)
    return {
        "permit_no": row["APPROVAL_ID"],
        "type": ptype or raw,
        "subtype": raw if ptype else "",
        "description": (row.get("APPROVAL_SCOPE") or row.get("PROJECT_SCOPE") or "").strip()[:1000],
        "status": (row.get("APPROVAL_STATUS") or "").strip(),
        "applied": (row.get("APPROVAL_CREATE_DATE") or "")[:10],
        "approved": "",
        "issued": (row.get("APPROVAL_ISSUE_DATE") or "")[:10],
        "completed": (row.get("APPROVAL_CLOSE_DATE") or "")[:10],
        "address": (row.get("GIS_ADDRESS") or "").strip(),
        "apn": (row.get("GIS_APN") or "").strip(),
        "owner": (row.get("APPROVAL_PERMIT_HOLDER") or "").strip(),
        "latitude": _num(row.get("GIS_LATITUDE")) or None,
        "longitude": _num(row.get("GIS_LONGITUDE")) or None,
        "project_id": row.get("PROJECT_ID") or "",
        "project_title": (row.get("PROJECT_TITLE") or "").strip(),
        "units": units,
        "adus": adus,
        "valuation": _num(row.get("APPROVAL_VALUATION")) or None,
    }


def parse_csv(text):
    return [to_record(r) for r in csv.DictReader(io.StringIO(text)) if r.get("APPROVAL_ID")]


def fetch(slug, year):
    cfg = load_agencies(enabled_only=False)[slug]
    base = cfg.get("permits", {}).get("base_url", DEFAULT_BASE).rstrip("/")
    if year < FIRST_YEAR:
        print(f"{year}: no per-year file before {FIRST_YEAR}; skipping")
        return 0
    url = f"{base}/approvals_created_{year}_datasd.csv"
    r = http.get(url, timeout=300, headers={"User-Agent": USER_AGENT})
    today = date.today()
    if (r.status_code in (403, 404) and year == today.year and year > FIRST_YEAR
            and (today - date(year, 1, 1)).days < NEW_YEAR_GRACE_DAYS):
        # The host answers 403 for a key it hasn't written yet. Only call it "not
        # published" if last year's file is still reachable, so a real block stays loud.
        # HEAD, not GET: only the status matters, and the file is tens of MB.
        prev = http.head(f"{base}/approvals_created_{year - 1}_datasd.csv", timeout=30,
                         allow_redirects=True, headers={"User-Agent": USER_AGENT})
        if prev.status_code == 200:
            print(f"NOTE: {year} file not yet published; skipping")
            return 0
    r.raise_for_status()
    records = parse_csv(r.content.decode("utf-8-sig", errors="replace"))
    if not records:
        raise RuntimeError(f"sd_permits: {url} parsed 0 approvals")
    out_dir = agency_data_dir(slug) / "permits"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"seshat-permits-{year}.jsonl"
    tmp = out.with_suffix(".tmp")
    with open(tmp, "w") as f:
        for rec in sorted(records, key=lambda p: (p["applied"], p["permit_no"])):
            f.write(json.dumps(rec, separators=(",", ":")) + "\n")
    tmp.replace(out)
    housing = [p for p in records if p["subtype"]]
    print(f"{out.name}: {len(records)} approvals, {len(housing)} adding homes "
          f"({sum(p['units'] for p in housing)} units, {sum(p['adus'] for p in housing)} ADUs)")
    return len(records)


def main():
    p = argparse.ArgumentParser(description="San Diego development approvals (seshat)")
    sub = p.add_subparsers(dest="command")
    f = sub.add_parser("fetch")
    f.add_argument("--agency", default="san_diego")
    f.add_argument("--year", type=int, default=date.today().year)
    args = p.parse_args()
    if args.command != "fetch":
        p.print_help()
        return
    fetch(args.agency, args.year)


if __name__ == "__main__":
    main()
