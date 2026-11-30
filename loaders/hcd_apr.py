#!/usr/bin/env python3
"""
Download and process HCD Annual Progress Report (APR) Table A data.

Downloads the statewide APR Table A from data.ca.gov, filters to Oceanside,
identifies downtown (D-District) projects via Oceanside GIS, and cross-
references with eTRAKit building permits by APN.

Usage:
    python hcd_apr.py download                # download + filter to Oceanside, then enrich + crossref
    python hcd_apr.py enrich                  # tag downtown via GIS identify
    python hcd_apr.py crossref                # cross-reference with eTRAKit
    python hcd_apr.py stats                   # show filing summary
    python hcd_apr.py stats --downtown        # downtown-only summary

Data source: https://data.ca.gov/dataset/housing-element-annual-progress-report-apr-data-by-jurisdiction-and-year
Output: data/reference/hcd-apr-oceanside.json
"""

import argparse
import csv
import io
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import requests

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
# Imported for its side effect: it starts GlitchTip, so a crash here is reported.
import civic_utils  # noqa: E402,F401

DATA_DIR = REPO_ROOT / "data"
REFERENCE_DIR = DATA_DIR / "reference"
APR_FILE = REFERENCE_DIR / "hcd-apr-oceanside.json"
APN_ZONES_FILE = REFERENCE_DIR / "apn-zones.json"
PERMITS_DIR = DATA_DIR / "oceanside" / "permits"

APR_CSV_URL = (
    "https://data.ca.gov/dataset/81b0841f-2802-403e-b48e-2ef4b751f77c"
    "/resource/c78b769d-cc02-4050-91ef-79ded665b5a8/download/tablea.csv"
)

GIS_BASEMAP = "https://gis.oceansideca.org/gis/rest/services/Basemap_Landbase/MapServer"
GIS_PLANNING = "https://gis.oceansideca.org/gis/rest/services/WebService/Planning/MapServer"
UA = "Mozilla/5.0 (X11; Linux x86_64) yimby-watchdog/1.0"

INCOME_FIELDS = [
    "acutely_low_income_dr", "acutely_low_income_ndr",
    "extremely_low_income_dr", "extremely_low_income_ndr",
    "vlow_income_dr", "vlow_income_ndr",
    "low_income_dr", "low_income_ndr",
    "mod_income_dr", "mod_income_ndr",
]

APR_KEEP_FIELDS = [
    "YEAR", "PRIOR_APN", "APN", "STREET_ADDRESS", "PROJECT_NAME",
    "JURS_TRACKING_ID", "UNIT_CAT", "TENURE", "APP_SUBMIT_DT",
    "ACUTELY_LOW_INCOME_DR", "ACUTELY_LOW_INCOME_NDR",
    "EXTREMELY_LOW_INCOME_DR", "EXTREMELY_LOW_INCOME_NDR",
    "VLOW_INCOME_DR", "VLOW_INCOME_NDR",
    "LOW_INCOME_DR", "LOW_INCOME_NDR",
    "MOD_INCOME_DR", "MOD_INCOME_NDR",
    "ABOVE_MOD_INCOME",
    "TOT_PROPOSED_UNITS", "TOT_APPROVED_UNITS", "TOT_DISAPPROVED_UNITS",
    "APP_SUBMITTED_SB35", "DENSITY_BONUS_RECEIVED", "DENSITY_BONUS_APPROVED",
    "APPLICATION_STATUS", "PROJECT_TYPE", "NOTES",
    "LATITUDE", "LONGITUDE", "STD_ADDRESS",
]

INT_FIELDS = {
    "acutely_low_income_dr", "acutely_low_income_ndr",
    "extremely_low_income_dr", "extremely_low_income_ndr",
    "vlow_income_dr", "vlow_income_ndr",
    "low_income_dr", "low_income_ndr",
    "mod_income_dr", "mod_income_ndr",
    "above_mod_income",
    "tot_proposed_units", "tot_approved_units", "tot_disapproved_units",
}

FLOAT_FIELDS = {"latitude", "longitude"}


def download_apr():
    """Download APR Table A CSV, filter to Oceanside, save locally."""
    print("Downloading APR Table A from data.ca.gov...", flush=True)
    resp = requests.get(APR_CSV_URL, timeout=120, headers={
        "User-Agent": UA,
        "Accept": "text/csv,*/*",
    })
    resp.raise_for_status()
    print(f"  Downloaded {len(resp.content):,} bytes", flush=True)

    records = []
    total = 0
    reader = csv.DictReader(io.StringIO(resp.text))
    for row in reader:
        total += 1
        if row.get("JURIS_NAME", "").strip().upper() != "OCEANSIDE":
            continue

        record = {}
        for field in APR_KEEP_FIELDS:
            val = (row.get(field, "") or "").strip()
            key = field.lower()
            if key in INT_FIELDS:
                try:
                    record[key] = int(val) if val else 0
                except ValueError:
                    record[key] = 0
            elif key in FLOAT_FIELDS:
                try:
                    record[key] = float(val) if val else None
                except ValueError:
                    record[key] = None
            else:
                record[key] = val

        apn = record.get("apn", "").replace("-", "")
        record["apn"] = apn

        record["affordable_units"] = sum(record.get(f, 0) for f in INCOME_FIELDS)
        records.append(record)

    print(f"  {total:,} statewide → {len(records)} Oceanside", flush=True)

    REFERENCE_DIR.mkdir(parents=True, exist_ok=True)
    APR_FILE.write_text(json.dumps(records, indent=2))
    print(f"  Saved to {APR_FILE}")
    return records


def identify_zone_wgs84(session, lat, lon):
    """Identify zoning + land use at WGS84 lat/lon. Returns (zones, is_downtown)."""
    zones = []
    is_downtown = False
    try:
        resp = session.get(
            f"{GIS_PLANNING}/identify",
            params={
                "geometry": f"{lon},{lat}",
                "geometryType": "esriGeometryPoint",
                "sr": "4326",
                "layers": "all:6,8,9,10",
                "tolerance": "5",
                "mapExtent": f"{lon - 0.005},{lat - 0.005},{lon + 0.005},{lat + 0.005}",
                "imageDisplay": "100,100,96",
                "returnGeometry": "false",
                "f": "json",
            },
            timeout=15,
        )
        for r in resp.json().get("results", []):
            attrs = r.get("attributes", {})
            code = attrs.get("Zoning Code Print", "")
            if code and code not in zones:
                zones.append(code)
            lu = attrs.get("Landuse_Code_Print", "")
            if lu == "DT":
                is_downtown = True
    except Exception as e:
        print(f"  GIS identify error ({lat},{lon}): {e}", flush=True)
    if not is_downtown:
        is_downtown = any(z.startswith("D-") for z in zones)
    return zones, is_downtown


def _query_parcel_centroid(session, apn):
    """Query GIS basemap for parcel centroid by APN. Returns (cx, cy) in State Plane 2230 or None."""
    try:
        resp = session.get(
            f"{GIS_BASEMAP}/2/query",
            params={
                "where": f"APN = '{apn}'",
                "outFields": "APN",
                "returnGeometry": "true",
                "outSR": "2230",
                "f": "json",
            },
            timeout=30,
        )
        features = resp.json().get("features", [])
        if features:
            ring = features[0]["geometry"]["rings"][0]
            cx = sum(p[0] for p in ring) / len(ring)
            cy = sum(p[1] for p in ring) / len(ring)
            return (cx, cy)
    except Exception as e:
        print(f"  Parcel query error for {apn}: {e}", flush=True)
    return None


def _identify_zone_sp(session, cx, cy):
    """Identify zoning + land use at State Plane 2230 point. Returns (zones, is_downtown)."""
    zones = []
    is_downtown = False
    try:
        resp = session.get(
            f"{GIS_PLANNING}/identify",
            params={
                "geometry": f"{cx},{cy}",
                "geometryType": "esriGeometryPoint",
                "sr": "2230",
                "layers": "all:6,8,9,10",
                "tolerance": "1",
                "mapExtent": f"{cx - 1000},{cy - 1000},{cx + 1000},{cy + 1000}",
                "imageDisplay": "100,100,96",
                "returnGeometry": "false",
                "f": "json",
            },
            timeout=15,
        )
        for r in resp.json().get("results", []):
            attrs = r.get("attributes", {})
            code = attrs.get("Zoning Code Print", "")
            if code and code not in zones:
                zones.append(code)
            lu = attrs.get("Landuse_Code_Print", "")
            if lu == "DT":
                is_downtown = True
    except Exception as e:
        print(f"  SP identify error: {e}", flush=True)
    if not is_downtown:
        is_downtown = any(z.startswith("D-") for z in zones)
    return zones, is_downtown


def enrich_downtown():
    """Tag APR records as downtown using GIS zoning identify + APN zone cache.

    Three-pass strategy:
    1. APN cache hit → use cached zones
    2. APN → GIS parcel centroid → zone identify (most accurate)
    3. Lat/lon → zone identify (fallback for APNs not in GIS)
    """
    if not APR_FILE.exists():
        print("No APR data. Run 'download' first.")
        return

    records = json.loads(APR_FILE.read_text())

    apn_cache = {}
    if APN_ZONES_FILE.exists():
        apn_cache = json.loads(APN_ZONES_FILE.read_text())

    # Pass 1: Cache hits
    need_apn_lookup = []
    need_latlon_lookup = []
    cached = 0
    for rec in records:
        apn = rec.get("apn", "")
        if apn and apn in apn_cache and not apn_cache[apn].get("error"):
            entry = apn_cache[apn]
            rec["zones"] = entry.get("zones", [])
            rec["is_downtown"] = entry.get("is_downtown", False)
            cached += 1
        elif apn and apn not in apn_cache:
            need_apn_lookup.append(rec)
        else:
            # No APN, or the city GIS has no such parcel: use the filing's own
            # coordinates. Without them the answer is unknown, not False.
            lat, lon = rec.get("latitude"), rec.get("longitude")
            if lat and lon:
                need_latlon_lookup.append(rec)
            else:
                rec["zones"] = []
                rec["is_downtown"] = None

    # Deduplicate APNs
    unique_apns = list(dict.fromkeys(r["apn"] for r in need_apn_lookup))
    print(f"  {len(records)} records: {cached} cached, {len(unique_apns)} APNs to query, {len(need_latlon_lookup)} lat/lon fallback", flush=True)

    session = requests.Session()
    session.headers["User-Agent"] = UA

    # Pass 2: APN → parcel centroid → zone identify
    apn_results = {}
    for i, apn in enumerate(unique_apns):
        centroid = _query_parcel_centroid(session, apn)
        if centroid:
            cx, cy = centroid
            zones, is_downtown = _identify_zone_sp(session, cx, cy)
            apn_results[apn] = {"zones": zones, "is_downtown": is_downtown, "centroid": [cx, cy],
                                "fetched": time.strftime("%Y-%m-%d")}
            apn_cache[apn] = apn_results[apn]
        else:
            apn_results[apn] = {"zones": [], "is_downtown": False, "centroid": None,
                                "fetched": time.strftime("%Y-%m-%d"), "error": "parcel_not_found"}
            apn_cache[apn] = apn_results[apn]

        if (i + 1) % 25 == 0 or i == len(unique_apns) - 1:
            dt = sum(1 for v in apn_results.values() if v.get("is_downtown"))
            print(f"  ...APN {i + 1}/{len(unique_apns)} ({dt} downtown)", flush=True)
        time.sleep(0.4)

    # Apply APN results; if parcel_not_found, try lat/lon instead
    for rec in need_apn_lookup:
        result = apn_results.get(rec["apn"], {})
        if result.get("error") == "parcel_not_found" and rec.get("latitude") and rec.get("longitude"):
            need_latlon_lookup.append(rec)
        elif result.get("error"):
            rec["zones"] = []
            rec["is_downtown"] = None
        else:
            rec["zones"] = result.get("zones", [])
            rec["is_downtown"] = result.get("is_downtown", False)

    # Pass 3: Lat/lon fallback (deduped by coordinate)
    seen_coords = {}
    unique_ll = []
    for rec in need_latlon_lookup:
        lat, lon = rec.get("latitude"), rec.get("longitude")
        if not lat or not lon or (lat == 0 and lon == 0):
            rec["zones"] = []
            rec["is_downtown"] = None
            continue
        key = f"{lat:.6f},{lon:.6f}"
        if key not in seen_coords:
            seen_coords[key] = None
            unique_ll.append(rec)

    if unique_ll:
        print(f"  {len(unique_ll)} unique lat/lon fallbacks", flush=True)

    for i, rec in enumerate(unique_ll):
        key = f"{rec['latitude']:.6f},{rec['longitude']:.6f}"
        zones, is_downtown = identify_zone_wgs84(session, rec["latitude"], rec["longitude"])
        seen_coords[key] = {"zones": zones, "is_downtown": is_downtown}
        if (i + 1) % 25 == 0 or i == len(unique_ll) - 1:
            dt = sum(1 for v in seen_coords.values() if v and v.get("is_downtown"))
            print(f"  ...lat/lon {i + 1}/{len(unique_ll)} ({dt} downtown)", flush=True)
        time.sleep(0.3)

    for rec in need_latlon_lookup:
        lat, lon = rec.get("latitude"), rec.get("longitude")
        if not lat or not lon:
            continue
        key = f"{lat:.6f},{lon:.6f}"
        result = seen_coords.get(key, {})
        if result:
            rec["zones"] = result.get("zones", [])
            # No zone back (a GIS error, or a point off the zoning map) is unknown.
            rec["is_downtown"] = True if result.get("is_downtown") else (False if rec["zones"] else None)

    # Save updated APN cache
    from pathlib import Path as _P
    _P(APN_ZONES_FILE).parent.mkdir(parents=True, exist_ok=True)
    _P(APN_ZONES_FILE).write_text(json.dumps(apn_cache, indent=2, sort_keys=True))
    print(f"  APN cache updated: {len(apn_cache)} entries", flush=True)

    APR_FILE.write_text(json.dumps(records, indent=2))

    downtown = sum(1 for r in records if r.get("is_downtown"))
    unknown = sum(1 for r in records if r.get("is_downtown") is None)
    print(f"  Enriched: {downtown} downtown, {len(records) - downtown - unknown} non-downtown, {unknown} unknown")
    return records


def _normalize_addr(addr):
    """Normalize address for matching."""
    if not addr:
        return ""
    addr = addr.upper().strip()
    import re as _re
    addr = _re.sub(r"\s+", " ", addr)
    addr = _re.sub(r"\bSTREET\b", "ST", addr)
    addr = _re.sub(r"\bAVENUE\b", "AVE", addr)
    addr = _re.sub(r"\bBOULEVARD\b", "BLVD", addr)
    addr = _re.sub(r"\bDRIVE\b", "DR", addr)
    addr = _re.sub(r"\bLANE\b", "LN", addr)
    addr = _re.sub(r"\bCOURT\b", "CT", addr)
    addr = _re.sub(r"\bROAD\b", "RD", addr)
    addr = _re.sub(r"\bHIGHWAY\b", "HWY", addr)
    addr = _re.sub(r"\bNORTH\b", "N", addr)
    addr = _re.sub(r"\bSOUTH\b", "S", addr)
    addr = _re.sub(r"\bEAST\b", "E", addr)
    addr = _re.sub(r"\bWEST\b", "W", addr)
    addr = _re.sub(r"[#,.]", "", addr)
    return addr.strip()


def _extract_street_number(addr):
    """Extract leading street number."""
    import re as _re
    m = _re.match(r"(\d+)", addr)
    return m.group(1) if m else ""


def _make_permit_summary(p):
    return {
        "permit_no": p.get("permit_no", ""),
        "type": p.get("type", ""),
        "description": (p.get("description", "") or "")[:120],
        "status": p.get("status", ""),
        "applied": p.get("applied", ""),
        "issued": p.get("issued", ""),
    }


# Building permit types that create a dwelling unit. Used only by the APN and
# address fallbacks; a tracking-ID match keeps whatever permit the city named.
NEW_UNIT_TYPES = {
    "BLD SFD OR DUPLEX", "BLD ACCESSORY DWELLING", "BLD MULTI FAMILY", "BLD MOBILE HOME",
    "BLD SINGLE FAMILY", "BLD NEW RESIDENTIAL", "BLD DUPLEX", "BLD CONDO",
    "BLD APARTMENT", "BLD TOWNHOUSE",
}
# A fallback permit must be applied for within this window of APP_SUBMIT_DT.
FALLBACK_DAYS_BEFORE = 365
FALLBACK_DAYS_AFTER = 3 * 365

_TRACKING_RE = None


def tracking_keys(text):
    """City permit/project numbers in a JURS_TRACKING_ID, as normalized keys.

    'T22-00007, DB22-00009, D22-00018' -> ['T22-7', 'DB22-9', 'D22-18'].
    eTRAKiT pads BLDG numbers to 4 digits and planning numbers to 5, and the APR
    is not consistent, so leading zeros are dropped on both sides.
    """
    global _TRACKING_RE
    if _TRACKING_RE is None:
        import re as _re
        _TRACKING_RE = _re.compile(r"\b([A-Z]+)(\d{2})-0*(\d+)\b")
    return [f"{p}{yy}-{int(n)}" for p, yy, n in _TRACKING_RE.findall((text or "").upper())]


def _parse_date(s):
    from datetime import datetime
    for fmt in ("%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime((s or "").strip(), fmt)
        except ValueError:
            pass
    return None


def _in_window(permit, submitted):
    applied = _parse_date(permit.get("applied"))
    if not applied or not submitted:
        return False
    days = (applied - submitted).days
    return -FALLBACK_DAYS_BEFORE <= days <= FALLBACK_DAYS_AFTER


def _load_jsonl(pattern):
    rows = []
    for f in sorted(PERMITS_DIR.glob(pattern)):
        for line in f.read_text().splitlines():
            if line.strip():
                rows.append(json.loads(line))
    return rows


def crossref_etrakit():
    """Link each APR record to the eTRAKiT permits and planning projects it names.

    1. tracking_id: JURS_TRACKING_ID is the city's own permit or project number.
    2. apn / address: only when the tracking ID is a planning number not in our
       scrape, and only new-unit permits applied for near APP_SUBMIT_DT. Matching every permit on
       the parcel attached roofing and solar permits, and 2021 permits to 2019
       filings.
    match_status says why a record has no link: no_permit_yet (still pending),
    outside_scrape (its numbers are from a year or prefix we never scraped),
    or unmatched.
    """
    if not APR_FILE.exists():
        print("No APR data. Run 'download' first.")
        return

    records = json.loads(APR_FILE.read_text())
    permits = _load_jsonl("etrakit-permits-*.jsonl")
    projects = _load_jsonl("etrakit-projects-*.jsonl")

    permit_by_key, project_by_key = {}, {}
    covered = set()  # (prefix, yy) series we scrape, e.g. ('BLDG', '22')
    for p in permits:
        for k in tracking_keys(p.get("permit_no")):
            permit_by_key[k] = p
            covered.add(k.split("-")[0])
    for p in projects:
        for k in tracking_keys(p.get("project_no")):
            project_by_key[k] = p
            covered.add(k.split("-")[0])

    by_apn = defaultdict(list)
    by_addr = defaultdict(list)
    for p in permits:
        if (p.get("type") or "").upper() not in NEW_UNIT_TYPES:
            continue
        if p.get("apn"):
            by_apn[p["apn"]].append(p)
        addr = _normalize_addr(p.get("address"))
        if addr:
            by_addr[addr].append(p)

    print(f"  eTRAKiT: {len(permits)} permits, {len(projects)} planning projects", flush=True)

    methods = Counter()
    statuses = Counter()
    for rec in records:
        keys = tracking_keys(rec.get("jurs_tracking_id"))
        named_permits = [permit_by_key[k] for k in keys if k in permit_by_key]
        named_projects = [project_by_key[k] for k in keys if k in project_by_key]
        method = None
        if named_permits or named_projects:
            method = "tracking_id"
            linked = named_permits
        elif any(k.startswith("BLDG") for k in keys):
            # The city named a building permit we never scraped (BLDG19, say).
            # Anything else on the parcel is a different permit.
            linked = []
        else:
            submitted = _parse_date(rec.get("app_submit_dt"))
            linked = [p for p in by_apn.get(rec.get("apn", ""), []) if _in_window(p, submitted)]
            if linked:
                method = "apn"
            else:
                addr = _normalize_addr(rec.get("street_address"))
                linked = [p for p in by_addr.get(addr, []) if _in_window(p, submitted)]
                method = "address" if linked else None

        rec["etrakit_permits"] = [_make_permit_summary(p) for p in linked[:20]]
        rec["etrakit_projects"] = [
            {"project_no": p.get("project_no", ""), "type": p.get("type", ""),
             "status": p.get("status", "")}
            for p in named_projects
        ]
        rec["has_building_permit"] = bool(linked)
        rec["match_method"] = method
        if method:
            status = "matched"
        elif (rec.get("application_status") or "").lower() == "pending":
            status = "no_permit_yet"
        elif keys and not any(k.split("-")[0] in covered for k in keys):
            status = "outside_scrape"
        else:
            status = "unmatched"
        rec["match_status"] = status
        methods[method or "none"] += 1
        statuses[status] += 1

    total = len(records)
    print(f"  Cross-referenced: {statuses['matched']}/{total} ({100 * statuses['matched'] / max(total, 1):.1f}%)")
    print(f"    By method: {dict(methods)}")
    print(f"    By status: {dict(statuses)}")

    APR_FILE.write_text(json.dumps(records, indent=2))
    return records


def cmd_stats(args):
    """Show APR filing statistics."""
    if not APR_FILE.exists():
        print("No APR data. Run 'download' first.")
        return

    records = json.loads(APR_FILE.read_text())
    downtown_only = getattr(args, "downtown", False)

    if downtown_only:
        records = [r for r in records if r.get("is_downtown")]
        print(f"=== Downtown (D-District) Filings ===\n")
    else:
        print(f"=== All Oceanside APR Filings ===\n")

    by_year = defaultdict(lambda: {
        "proposed": 0, "approved": 0, "disapproved": 0,
        "affordable": 0, "above_mod": 0,
        "with_permit": 0, "rows": 0,
        "by_cat": Counter(), "by_type": Counter(),
    })

    for rec in records:
        year = rec.get("year", "")
        d = by_year[year]
        d["proposed"] += rec.get("tot_proposed_units", 0)
        d["approved"] += rec.get("tot_approved_units", 0)
        d["disapproved"] += rec.get("tot_disapproved_units", 0)
        d["affordable"] += rec.get("affordable_units", 0)
        d["above_mod"] += rec.get("above_mod_income", 0)
        d["with_permit"] += 1 if rec.get("has_building_permit") else 0
        d["rows"] += 1
        d["by_cat"][rec.get("unit_cat", "")] += rec.get("tot_proposed_units", 0)
        d["by_type"][rec.get("project_type", "")] += rec.get("tot_proposed_units", 0)

    print(f"{'Year':<6} {'Filed':>8} {'Appr':>8} {'Deny':>8} {'Afford':>8} {'Mkt':>8} {'w/Permit':>9} {'Rows':>6}")
    print("-" * 70)
    for y in sorted(by_year):
        d = by_year[y]
        print(f"{y:<6} {d['proposed']:>8} {d['approved']:>8} {d['disapproved']:>8} "
              f"{d['affordable']:>8} {d['above_mod']:>8} {d['with_permit']:>9} {d['rows']:>6}")

    print(f"\n{'Year':<6}  Unit categories (proposed)")
    print("-" * 60)
    for y in sorted(by_year):
        cats = ", ".join(f"{cat}={n}" for cat, n in by_year[y]["by_cat"].most_common() if n > 0)
        print(f"{y:<6}  {cats}")

    if not downtown_only:
        dt_records = [r for r in records if r.get("is_downtown")]
        if dt_records:
            dt_total = sum(r.get("tot_proposed_units", 0) for r in dt_records)
            all_total = sum(r.get("tot_proposed_units", 0) for r in records)
            print(f"\nDowntown share: {dt_total:,} / {all_total:,} = {100 * dt_total / all_total:.1f}%")

    # Show large projects
    big = sorted(records, key=lambda r: r.get("tot_proposed_units", 0), reverse=True)[:10]
    print(f"\nTop 10 projects by proposed units:")
    for r in big:
        dt = " [DT]" if r.get("is_downtown") else ""
        bp = " +BP" if r.get("has_building_permit") else ""
        print(f"  {r.get('year','')} {r.get('tot_proposed_units',0):>5}u  "
              f"{r.get('project_name','') or r.get('street_address','')}{dt}{bp}")


def main():
    parser = argparse.ArgumentParser(description="HCD APR Table A loader")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("download", help="Download + filter APR Table A to Oceanside, then enrich + crossref")
    sub.add_parser("enrich", help="Tag downtown via GIS identify")
    sub.add_parser("crossref", help="Cross-reference with eTRAKit permits")

    stats_p = sub.add_parser("stats", help="Show filing statistics")
    stats_p.add_argument("--downtown", action="store_true", help="Downtown only")

    args = parser.parse_args()

    if args.command == "download":
        # A bare download writes records with no zones or is_downtown, and the
        # nightly export publishes whatever the file holds. On 2026-11-01 a lone
        # download left apr_filings.parquet with every row non-downtown for a
        # month. So download always finishes the job.
        download_apr()
        enrich_downtown()
        crossref_etrakit()
    elif args.command == "enrich":
        enrich_downtown()
    elif args.command == "crossref":
        crossref_etrakit()
    elif args.command == "stats":
        cmd_stats(args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
