#!/usr/bin/env python3
"""One fixed reading of how the watchdog ran over the last N days, as JSON.

Reads only what the pipeline already writes: data/pipeline-cron.log, the doctor's
data/pipeline-doctor.jsonl, data/pipeline/errors.jsonl, discovery.jsonl,
burn-governor.jsonl, escribe-sweep.log, the open civic-pipeline alert and the error
factory's gordian and fix state (~/.local/state/factory). Writes
nothing. The /watchdog prompt runs this so every status answer counts the same way.

    python3 scripts/watchdog_report.py            # last night (1 day)
    python3 scripts/watchdog_report.py --days 7   # the week
"""
import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
ALERT = Path.home() / ".claude" / "state" / "civic-pipeline-alert.md"
FACTORY = Path.home() / ".local" / "state" / "factory"
PROJECT = "yimby-watchdog"

LINE = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] \[(\w[\w-]*)\] (.*)$")
START = re.compile(r"Starting civic pipeline \(mode=(\w+) run=(\S+)\)")
EXTRACT = re.compile(r"Extractions: (\d+) hot \+ (\d+) cold = (\d+) total")
SWEEP_NEW = re.compile(r"^(\w+): (\d+) new documents")


def ts(s):
    """Any timestamp the pipeline writes, as naive local time. Offsets are dropped:
    every writer runs on workhorse in Pacific time."""
    return datetime.fromisoformat(s.replace(" ", "T")[:19])


def local(s):
    """A factory timestamp as naive local time. Unlike the pipeline's logs, the factory
    writes some in UTC with an offset, so convert those rather than drop the offset."""
    d = datetime.fromisoformat(s)
    return d.astimezone().replace(tzinfo=None) if d.tzinfo else d


def jsonl(path):
    if not path.exists():
        return []
    out = []
    for line in path.open(errors="replace"):
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def runs(log_path, since):
    """Each civic-pipeline run that started at or after `since`, from the cron log."""
    out, cur = [], None
    if not log_path.exists():
        return out
    for line in log_path.open(errors="replace"):
        m = LINE.match(line.rstrip("\n"))
        if not m or m.group(2) != "local":
            continue
        when, msg = ts(m.group(1)), m.group(3)
        s = START.search(msg)
        if s:
            cur = {"run_id": s.group(2), "start": when, "end": None, "complete": False,
                   "errors": [], "extractions": None}
            if when >= since:
                out.append(cur)
            continue
        if cur is None:
            continue
        if msg.startswith("ERROR:"):
            cur["errors"].append(msg[len("ERROR:"):].strip())
        e = EXTRACT.search(msg)
        if e:
            cur["extractions"] = {"hot": int(e.group(1)), "cold": int(e.group(2)),
                                  "total": int(e.group(3))}
        if msg.startswith("Pipeline complete"):
            cur["end"], cur["complete"] = when, True
    for r in out:
        r["kind"] = "nightly" if r["start"].hour < 12 else "evening"
        r["minutes"] = round((r["end"] - r["start"]).total_seconds() / 60) if r["end"] else None
        r["start"] = r["start"].isoformat()
        r["end"] = r["end"].isoformat() if r["end"] else None
    return out


def doctor(since):
    rows = [d for d in jsonl(DATA / "pipeline-doctor.jsonl") if d.get("timestamp")]
    window = [d for d in rows if ts(d["timestamp"]) >= since]
    before = [d for d in rows if ts(d["timestamp"]) < since]
    if not rows:
        return None
    last = rows[-1]
    base = before[-1] if before else (window[0] if window else last)
    rem = lambda d: (d.get("stats") or {}).get("remaining_files")
    return {
        "last_run": last["timestamp"][:19],
        "status": last.get("status"),
        "findings": last.get("findings", []),
        "fixes_applied": sum(len(d.get("fixes_applied", [])) for d in window),
        "run_warnings": (last.get("stats") or {}).get("run_warnings", []),
        "auth_status": (last.get("stats") or {}).get("auth_status"),
        "backlog_now": rem(last),
        "backlog_yimby": (last.get("stats") or {}).get("remaining_yimby"),
        "transcripts_left": (last.get("stats") or {}).get("remaining_transcripts"),
        "backlog_at_start": rem(base),
    }


def errors(since):
    rows = [e for e in jsonl(DATA / "pipeline" / "errors.jsonl")
            if e.get("ts") and ts(e["ts"]) >= since]
    by = Counter((e.get("agency"), e.get("phase")) for e in rows)
    return {"count": len(rows),
            "by_agency_phase": [{"agency": a, "phase": p, "n": n} for (a, p), n in by.most_common()]}


def discovery(since, enabled):
    new = defaultdict(int)
    seen = set()
    for d in jsonl(DATA / "pipeline" / "discovery.jsonl"):
        if d.get("ts") and ts(d["ts"]) >= since:
            seen.add(d.get("agency"))
            new[d.get("agency")] += d.get("docs_new") or 0
    return {
        "docs_new_total": sum(new.values()),
        "docs_new_by_agency": dict(sorted(new.items(), key=lambda kv: -kv[1])),
        "agencies_with_new_docs": sum(1 for v in new.values() if v),
        "enabled_not_checked": sorted(set(enabled) - seen),
    }


def burn(since):
    rows = [b for b in jsonl(DATA / "pipeline" / "burn-governor.jsonl")
            if b.get("ts") and ts(b["ts"]) >= since]
    blocked = Counter(b.get("reason", "")[:80] for b in rows if not b.get("go"))
    went = [b for b in rows if b.get("go")]
    return {
        "checks": len(rows),
        "slots_burned": len(went),
        "blocked_reasons": dict(blocked.most_common()),
        "last": rows[-1] if rows else None,
    }


def sweep(since):
    path = DATA / "escribe-sweep.log"
    new = defaultdict(int)
    if path.exists():
        for line in path.open(errors="replace"):
            m = LINE.match(line.rstrip("\n"))
            if not m or ts(m.group(1)) < since:
                continue
            s = SWEEP_NEW.match(m.group(3))
            if s and int(s.group(2)):
                new[s.group(1)] += int(s.group(2))
    return dict(new)


def gordian(since, state_dir=FACTORY):
    """Gordian issues for this project with an event in the window: escalated (a failure
    repeated across days), researched (report and verdict) or closed. Each carries
    the factory's fix outcomes for its GitHub issue."""
    state_dir = Path(state_dir)
    try:
        issues = json.loads((state_dir / "gordian-state.json").read_text()).get("issues", {})
    except (OSError, ValueError):
        return None
    try:
        fixes = json.loads((state_dir / "fix-state.json").read_text()).get("attempts", {})
    except (OSError, ValueError):
        fixes = {}
    out = []
    for key, rec in issues.items():
        if not key.startswith(PROJECT + "/"):
            continue
        events = {}
        for ev in ("escalated", "researched", "closed"):
            try:
                when = local(rec[ev]) if rec.get(ev) else None
            except ValueError:
                continue
            if when and when >= since:
                events[ev] = when.isoformat(timespec="minutes")
        if not events:
            continue
        out.append({
            "issue": key,
            "github": rec.get("github"),
            "title": rec.get("title"),
            "status": rec.get("status"),
            "verdict": rec.get("verdict"),
            "report": rec.get("report"),
            "incident": rec.get("incident"),
            "failure_days": rec.get("days", []),
            "events_in_window": events,
            "fix_attempts": fixes.get(rec.get("github") or "", []),
        })
    return sorted(out, key=lambda g: min(g["events_in_window"].values()))


def report(days, now=None):
    now = now or datetime.now()  # noqa: DTZ005 - naive Pacific, like every log it reads
    since = now - timedelta(days=days)
    agencies = yaml.safe_load((ROOT / "agencies.yaml").read_text()).get("agencies", {})
    enabled = [k for k, v in agencies.items() if v.get("enabled", True)]
    rs = runs(DATA / "pipeline-cron.log", since)
    return {
        "generated": now.isoformat(timespec="seconds"),
        "window_days": days,
        "since": since.isoformat(timespec="seconds"),
        "runs": rs,
        "runs_incomplete": [r["run_id"] for r in rs if not r["complete"]],
        "extractions_total": sum((r["extractions"] or {}).get("total", 0) for r in rs),
        "doctor": doctor(since),
        "errors": errors(since),
        "discovery": discovery(since, enabled),
        "escribe_sweep_new": sweep(since),
        "burn_governor": burn(since),
        "agencies_enabled": len(enabled),
        "alert_open": ALERT.read_text()[:2000] if ALERT.exists() else None,
        "gordian": gordian(since),
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--days", type=float, default=1, help="window length (default 1)")
    a = p.parse_args(argv)
    json.dump(report(a.days), sys.stdout, indent=1, default=str)
    print()


if __name__ == "__main__":
    main()
