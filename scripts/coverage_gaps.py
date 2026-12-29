#!/usr/bin/env python3
"""Meetings we lost: held meetings with no documents, dated on or after the agency's
`watching_since` and at least 7 days old.

A meeting before `watching_since` is backfill, not loss, and is not counted
(Thomas, 2026-12-29). Unlike the doctor's check this reads all history from that
date and includes rows that advertise no document URL (Laserfiche rows carry none),
marked as such. It sees a meeting with no documents, not one with some missing.

    python3 scripts/coverage_gaps.py [--agency SLUG] [--list]
"""
import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import civic_utils  # noqa: E402
from civic_utils import load_agencies, agency_meetings_dir, agency_docs_dir, unwatched  # noqa: E402
from pipeline_doctor import (_docs_for, _normalize_body, _body_matches,  # noqa: E402
                             _advertises_document, normalize_date)

CANCEL = re.compile(r"cancel", re.I)


def gaps(slug, cfg, now):
    """Return (since, counted, [(date, body, mid, advertises)]) for one agency."""
    since = civic_utils.watching_since(slug)
    mdir = agency_meetings_dir(slug)
    if not since or not mdir.exists():
        return since, 0, []
    configured = cfg.get("bodies") or []
    if isinstance(configured, dict):
        configured = list(configured.values())
    bodies = {_normalize_body(b) for b in configured if isinstance(b, str)} - {""}
    ddir = agency_docs_dir(slug)
    names = sorted(f.name for f in ddir.iterdir()
                   if f.suffix == ".txt" and f.stat().st_size > 0) if ddir.exists() else []
    counted, out = 0, []
    for d in mdir.iterdir():
        try:
            m = json.loads((d / "meeting.json").read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(m, dict) or any(m.get(k) for k in
                                           ("cancelled", "superseded_by", "stale", "no_assets")):
            continue
        if bodies and not _body_matches(bodies, m.get("body")):
            continue
        if unwatched(slug, m.get("body")) or m.get("city_items") == 0:
            continue
        date = normalize_date(m.get("date") or "")
        if not date or date < since:
            continue
        try:
            if (now - datetime.strptime(date, "%Y-%m-%d")).days < 7:
                continue
        except ValueError:
            continue
        if CANCEL.search(m.get("title") or ""):
            continue
        counted += 1
        mine = _docs_for(names, d.name)
        if mine:
            continue
        out.append((date, m.get("body") or "", d.name, _advertises_document(m)))
    return since, counted, sorted(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--agency")
    ap.add_argument("--list", action="store_true", help="print each meeting")
    a = ap.parse_args()
    now = datetime.now()
    total = 0
    for slug, cfg in load_agencies().items():
        if a.agency and slug != a.agency:
            continue
        since, counted, rows = gaps(slug, cfg, now)
        if not since:
            print(f"{slug}: no watching_since in agencies.yaml")
            continue
        total += len(rows)
        if rows or a.agency:
            noad = sum(1 for r in rows if not r[3])
            extra = f" ({noad} advertise no document)" if noad else ""
            print(f"{slug}: {len(rows)}/{counted} meetings since {since} have no documents{extra}")
        if a.list:
            for date, body, mid, adv in rows:
                print(f"    {date}  {body[:40]:40}  {mid}{'' if adv else '  [no url]'}")
    print(f"total: {total}")


if __name__ == "__main__":
    main()
