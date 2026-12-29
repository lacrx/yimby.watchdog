#!/usr/bin/env python3
"""Spend the Claude plan's unused weekly allowance on the cold extraction backlog.

Thomas's plan resets every Friday at 11:00 Pacific, and whatever is unused then is lost.
Since pi took over he has used 30% to 65% of a week himself, and the pipeline about 30%.
This drains the 2,000-document cold queue into the gap, in the hours he does not work.

When it may burn (Pacific):
  - 01:00 to 06:00 every night. He was active then on under 5% of days, and a 5-hour
    window opened at 1 AM resets at 6, before his earliest start in four weeks (6:55).
  - Friday 06:00 to 11:00, the last five hours before the reset: use it or lose it.

How much, decided every --step minutes from a live `claude-usage --json` reading:
  week room   = 95% - used - reserve. The reserve is his expected use until the reset
                (7% a day, his four-week mean) plus an 8% heavy-day buffer. On Friday
                morning the reserve is 3%: nothing after 11:00 can use it.
  pace room   = the straight line from 0% at the reset to 95% a week later, one day
                ahead of now, minus used. His heavy days come in runs (Dec 6-9 used 61%
                in four days), so a burn front-loaded into the weekend could starve
                one later in the week.
  window room = 90% of the 5-hour window at night, 45% on Friday morning (he may be up).
A step runs only if all three are positive. No reading means no burn: an unreadable
usage endpoint is never a reason to guess.

Replayed hour by hour against the weeks of Nov 27, Dec 4 and Dec 11, this lifts a light
week from 61% to 93% and an average one from 91% to 95%, with no cap hit caused.
Report: reports.lacrx.com/2026-12-21-pace-governor-v2-shaped-by-your-usage.html

Each step runs `extract_structured.py --queue cold --minutes <step>` as WORKERS
processes (4 by default), each taking its own shard of the queue. Two left the 5-hour
window under half full at 6 AM (48% on Dec 29); each worker is its own `claude -p`
call per document, so more of them change throughput only. Exit 0 always for "nothing to do";
every decision is one JSON line in data/pipeline/burn-governor.jsonl.

    ./burn-governor              # the cron entry point (wrapper sets auth and venv)
    python3 burn_governor.py --dry-run   # print the decision and stop
"""

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

PT = ZoneInfo("America/Los_Angeles")
ROOT = Path(__file__).resolve().parent
LOG = ROOT / "data" / "pipeline" / "burn-governor.jsonl"

TARGET = 95.0          # % of the week to reach by the reset
MEAN_DAY = 7.0         # Thomas's own mean use, % of a week per day (Nov 25 - Dec 21)
BUFFER = 8.0           # one heavy day above the mean
FRIDAY_RESERVE = 3.0
NIGHT_WINDOW = 90.0    # % of the 5-hour window the burn may fill
FRIDAY_WINDOW = 45.0
WEEK = timedelta(days=7)


def burn_slot(now):
    """'night', 'friday' or None for a Pacific datetime."""
    if 1 <= now.hour < 6:
        return "night"
    if now.weekday() == 4 and 6 <= now.hour < 11:
        return "friday"
    return None


def slot_minutes_left(now):
    """Minutes until the current burn slot ends (06:00 or Friday 11:00)."""
    end_hour = 6 if burn_slot(now) == "night" else 11
    end = now.replace(hour=end_hour, minute=0, second=0, microsecond=0)
    return (end - now).total_seconds() / 60


def decide(now, week_used, week_resets, window_used):
    """Return (go, reason, rooms). Percentages are 0-100; times are aware datetimes."""
    slot = burn_slot(now)
    if slot is None:
        return False, "outside the burn hours", {}
    hours_left = max(0.0, (week_resets - now).total_seconds() / 3600)
    if slot == "friday":
        reserve = FRIDAY_RESERVE
        window_cap = FRIDAY_WINDOW
    else:
        reserve = hours_left / 24 * MEAN_DAY + BUFFER
        window_cap = NIGHT_WINDOW
    elapsed = (WEEK - (week_resets - now)) / WEEK
    pace_line = min(TARGET, TARGET * (elapsed + 1 / 7))
    rooms = {
        "week": round(TARGET - week_used - reserve, 1),
        "pace": round(pace_line - week_used, 1),
        "window": round(window_cap - window_used, 1),
    }
    short = [k for k, v in rooms.items() if v <= 0]
    if short:
        return False, "no %s room" % "/".join(short), rooms
    return True, slot, rooms


def read_usage():
    """(week_used, week_resets, window_used) from claude-usage, or raise RuntimeError."""
    try:
        p = subprocess.run(["claude-usage", "--json"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        raise RuntimeError("claude-usage did not run: %s" % e)
    if p.returncode != 0:
        raise RuntimeError("claude-usage exit %d: %s" % (p.returncode, p.stderr.strip()[:200]))
    try:
        d = json.loads(p.stdout)
        week, window = d["seven_day"], d["five_hour"]
        pct = lambda w: float(w.get("utilization_precise", w["utilization"]))
        resets = datetime.fromisoformat(week["resets_at"].replace("Z", "+00:00")).astimezone(PT)
        return pct(week), resets, pct(window or {"utilization": 0})
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise RuntimeError("claude-usage output not understood: %s" % e)


def pipeline_running():
    """True while civic-pipeline holds data/.pipeline.pid. Checked before every step:
    the 1 AM run does its own cold extraction until 4, on the same queue."""
    try:
        pid = int((ROOT / "data" / ".pipeline.pid").read_text().strip())
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False


def log(entry):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    entry = {"ts": datetime.now(PT).isoformat(timespec="seconds"), **entry}
    with LOG.open("a") as f:
        f.write(json.dumps(entry) + "\n")
    print(json.dumps(entry), flush=True)


def run_step(minutes, workers):
    """Run one extraction step across `workers` shards. Returns the worst exit code."""
    cmd = [sys.executable, str(ROOT / "transforms" / "extract_structured.py"),
           "--queue", "cold", "--skip-forward-backlog", "--minutes", str(minutes)]
    procs = []
    with open(ROOT / "data" / "structured-extraction.log", "a") as out:
        for i in range(workers):
            shard = ["--shard", "%d/%d" % (i, workers)] if workers > 1 else []
            procs.append(subprocess.Popen(cmd + shard, stdin=subprocess.DEVNULL,
                                          stdout=out, stderr=subprocess.STDOUT, cwd=ROOT))
            time.sleep(5)  # stagger: the shards presplit and read the queue at start
        return max(p.wait() for p in procs)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="print the decision, run nothing")
    ap.add_argument("--step", type=int, default=15, help="minutes per extraction step")
    ap.add_argument("--workers", type=int, default=int(os.environ.get("BURN_WORKERS", 4)))
    a = ap.parse_args(argv)

    steps = 0
    while True:
        now = datetime.now(PT)
        if pipeline_running():
            log({"go": False, "reason": "pipeline running", "steps": steps})
            return 0
        try:
            week, resets, window = read_usage()
        except RuntimeError as e:
            log({"go": False, "reason": str(e), "steps": steps})
            return 0
        go, reason, rooms = decide(now, week, resets, window)
        entry = {"go": go, "reason": reason, "week": week, "window": window, "rooms": rooms,
                 "steps": steps}
        if not go or a.dry_run:
            log({**entry, "dry_run": a.dry_run} if a.dry_run else entry)
            return 0
        # A step never runs past its slot: past Friday 11:00 it would spend the new week.
        minutes = min(a.step, slot_minutes_left(now) - 2)
        if minutes < 3:
            log({**entry, "go": False, "reason": "slot ends in under 5 minutes"})
            return 0
        log({**entry, "minutes": round(minutes, 1)})
        rc = run_step(round(minutes, 1), a.workers)
        steps += 1
        if rc == 2:
            log({"go": False, "reason": "extraction hit a usage limit", "steps": steps})
            return 0
        if rc != 0:
            log({"go": False, "reason": "extraction exit %d" % rc, "steps": steps})
            return 1


if __name__ == "__main__":
    sys.exit(main())
