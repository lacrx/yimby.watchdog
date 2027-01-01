#!/usr/bin/env python3
"""Spend the Claude plan's unused weekly allowance on the cold extraction backlog.

Thomas's plan resets every Friday at 11:00 Pacific, and whatever is unused then is lost.
Since pi took over he has used 30% to 65% of a week himself, and the pipeline about 30%.
This drains the 2,000-document cold queue into the gap, in the hours he does not work.

When it may burn (Pacific):
  - 01:00 to 06:00 every night. He was active then on under 5% of days, and a 5-hour
    window opened at 1 AM resets at 6, before his earliest start in four weeks (6:55).
  - Friday 06:00 to 11:00, the last five hours before the reset: use it or lose it.
  - 10:00 to 17:00 any day, only while idle: the 5-hour window rose under IDLE_DELTA
    points between two readings 15 minutes apart with no burn running. The window
    counts every device on the plan (neo too), so this sees him wherever he works.
    Once burning, a step whose window use per worker runs ACTIVE_FACTOR times the
    expected rate means someone else is using the plan, and the day burn stops.

How much, decided every --step minutes from a live `claude-usage --json` reading:
  week room   = 95% - used - reserve. The reserve is his expected use until the reset
                (7% a day, his four-week mean) plus an 8% heavy-day buffer. On Friday
                morning the reserve is 3%: nothing after 11:00 can use it.
  pace room   = the straight line from 0% at the reset to 95% a week later, one day
                ahead of now, minus used. His heavy days come in runs (Dec 6-9 used 61%
                in four days), so a burn front-loaded into the weekend could starve
                one later in the week.
  window room = 90% of the 5-hour window at night, 45% on Friday morning (he may be up),
                60% by day (leaves him most of a window if he sits down).
A step runs only if all three are positive. No reading means no burn: an unreadable
usage endpoint is never a reason to guess.

Replayed hour by hour against the weeks of Nov 27, Dec 4 and Dec 11, this lifts a light
week from 61% to 93% and an average one from 91% to 95%, with no cap hit caused.
Report: reports.lacrx.com/2026-12-21-pace-governor-v2-shaped-by-your-usage.html

Each step runs `extract_structured.py --queue cold --minutes <step>` as N worker
processes, each taking its own shard of the queue. Each worker is its own `claude -p`
call per document, so N changes throughput only. N is steered, not fixed: each step
measures the window points one worker spent per minute, then picks N so the window
room left is spent by the window reset or the slot end, whichever comes first.
N rises by at most MAX_RAISE a step (readings lag and documents vary in size), but
drops at once to whatever keeps one step inside the room, so it cannot overshoot the
cap by more than SAFETY. --workers or BURN_WORKERS fixes N instead. Exit 0 always for "nothing to do";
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
DAY_WINDOW = 60.0
DAY_HOURS = (10, 17)
IDLE_DELTA = 0.5       # window points in 15 idle minutes; one pi exchange is more
IDLE_GAP = 20          # minutes: an older reading cannot vouch for the last 15
ACTIVE_FACTOR = 2.0    # a step spending twice the expected rate has company
WEEK = timedelta(days=7)

DEFAULT_RATE = 2.5 / 15  # window points per worker-minute, Dec 29 (2 workers, 4-6 AM)
START_WORKERS = 2
MIN_WORKERS, MAX_WORKERS = 1, 8   # 8 cores on workhorse
MAX_RAISE = 2
SAFETY = 3.0           # window points kept clear of the cap after a step
SLOT_END = {"night": 6, "friday": 11, "day": DAY_HOURS[1]}


def burn_slot(now):
    """'night', 'friday', 'day' or None for a Pacific datetime."""
    if 1 <= now.hour < 6:
        return "night"
    if now.weekday() == 4 and 6 <= now.hour < 11:
        return "friday"
    if DAY_HOURS[0] <= now.hour < DAY_HOURS[1]:
        return "day"
    return None


def slot_minutes_left(now):
    """Minutes until the current burn slot ends."""
    end_hour = SLOT_END.get(burn_slot(now), 11)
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
        window_cap = DAY_WINDOW if slot == "day" else NIGHT_WINDOW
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


def plan_workers(prev, rate, room, horizon, step):
    """Workers for the next step, or 0 when the window has no safe room.

    prev: last step's count. rate: window points per worker-minute. room: window points
    left under the cap. horizon: minutes until the window resets or the slot ends.
    step: minutes this step will run.
    """
    if room <= SAFETY:
        return 0
    steer = room / (rate * max(horizon, step))      # spend the room by the horizon
    steer = max(prev - MAX_RAISE, min(prev + MAX_RAISE, int(steer)))
    ceiling = int((room - SAFETY) / (rate * step))  # one step never passes the cap
    if ceiling < MIN_WORKERS:
        return 0
    return max(MIN_WORKERS, min(steer, ceiling, MAX_WORKERS))


def idle(prev, now, window, window_resets):
    """True if the reading before this run shows the plan untouched since."""
    if not prev or prev.get("go") or prev.get("window") is None:
        return False
    try:
        age = (now - datetime.fromisoformat(prev["ts"])).total_seconds() / 60
    except (KeyError, ValueError, TypeError):
        return False
    same_window = prev.get("window_resets") == (window_resets.isoformat() if window_resets else None)
    return age <= IDLE_GAP and same_window and window - prev["window"] < IDLE_DELTA


def last_entry():
    """The last decision logged, or None."""
    try:
        with LOG.open("rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 4096))
            lines = f.read().decode(errors="replace").splitlines()
        return json.loads(lines[-1]) if lines else None
    except (OSError, ValueError, IndexError):
        return None


def read_usage():
    """(week_used, week_resets, window_used, window_resets), or raise RuntimeError.
    window_resets is None when the 5-hour window has not opened.

    claude-usage reads the ~/.claude login, to a tenth of a point. That login lapses
    every 8 hours and for good every few weeks (2027-01-01: two mid-run stops), so a
    failure falls back to the setup-token's own reading, whole points only."""
    try:
        return read_claude_usage()
    except RuntimeError as e:
        try:
            return read_stream_usage()
        except RuntimeError as e2:
            raise RuntimeError("%s; fallback: %s" % (e, e2))


def read_stream_usage():
    """Usage from the rate_limit_event a one-word Haiku `claude -p` emits. It runs on
    the extraction's setup-token, so it needs no ~/.claude login. Utilization comes
    as a 0-1 fraction to 2 places, resets as epoch seconds."""
    from civic_utils import claude_p_command
    cmd, env = claude_p_command()
    i = cmd.index("--output-format")
    cmd[i + 1:i + 2] = ["stream-json", "--verbose", "--model", "haiku",
                        "--no-session-persistence"]
    try:
        p = subprocess.run(cmd, input="Reply with exactly: OK", capture_output=True,
                           text=True, timeout=120, env=env)
    except (OSError, subprocess.SubprocessError) as e:
        raise RuntimeError("claude -p did not run: %s" % e)
    for line in p.stdout.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("type") != "rate_limit_event":
            continue
        try:
            w = d["rate_limit_info"]["unifiedWindows"]
            week, window = w["seven_day"], w.get("five_hour")
            when = lambda s: datetime.fromtimestamp(s, PT)
            win_resets = when(window["resetsAt"]) if window and window.get("resetsAt") else None
            return (round(week["utilization"] * 100, 1), when(week["resetsAt"]),
                    round((window or {}).get("utilization", 0) * 100, 1), win_resets)
        except (KeyError, TypeError, ValueError) as e:
            raise RuntimeError("rate_limit_event not understood: %s" % e)
    raise RuntimeError("claude -p exit %d with no rate_limit_event" % p.returncode)


def read_claude_usage():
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
        when = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(PT)
        win_resets = when(window["resets_at"]) if window and window.get("resets_at") else None
        return pct(week), when(week["resets_at"]), pct(window or {"utilization": 0}), win_resets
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


def clamp_rate(rate):
    """Keep a measured rate sane. The floor is the tighter side: usage can post late,
    and a rate read too low would let the next step's ceiling past the cap."""
    return max(DEFAULT_RATE / 2, min(DEFAULT_RATE * 4, rate))


def seed_rate():
    """The last measured worker rate from the log, else DEFAULT_RATE."""
    try:
        with LOG.open("rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 65536))
            lines = f.read().decode(errors="replace").splitlines()
    except OSError:
        return DEFAULT_RATE
    for line in reversed(lines):
        try:
            rate = json.loads(line).get("rate")
        except (ValueError, AttributeError):
            continue
        if isinstance(rate, (int, float)) and rate > 0:
            return clamp_rate(rate)
    return DEFAULT_RATE


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="print the decision, run nothing")
    ap.add_argument("--step", type=int, default=15, help="minutes per extraction step")
    env_workers = os.environ.get("BURN_WORKERS")
    ap.add_argument("--workers", type=int, default=int(env_workers) if env_workers else None,
                    help="fix the worker count instead of steering it")
    a = ap.parse_args(argv)

    prev = last_entry()
    rate = seed_rate()
    workers = a.workers or START_WORKERS
    steps = 0
    while True:
        now = datetime.now(PT)
        if pipeline_running():
            log({"go": False, "reason": "pipeline running", "steps": steps})
            return 0
        try:
            week, resets, window, win_resets = read_usage()
        except RuntimeError as e:
            log({"go": False, "reason": str(e), "steps": steps})
            return 0
        go, reason, rooms = decide(now, week, resets, window)
        entry = {"go": go, "reason": reason, "week": week, "window": window, "rooms": rooms,
                 "steps": steps,
                 "window_resets": win_resets.isoformat() if win_resets else None}
        slot = burn_slot(now)
        if go and slot == "day" and steps == 0 and not idle(prev, now, window, win_resets):
            go, entry = False, {**entry, "go": False, "reason": "day: not idle yet"}
        if not go or a.dry_run:
            log({**entry, "dry_run": a.dry_run} if a.dry_run else entry)
            return 0
        # A step never runs past its slot: past Friday 11:00 it would spend the new week.
        minutes = min(a.step, slot_minutes_left(now) - 2)
        if minutes < 3:
            log({**entry, "go": False, "reason": "slot ends in under 5 minutes"})
            return 0
        if not a.workers:
            # No open window means the first call opens one, 5 hours long.
            win_left = (win_resets - now).total_seconds() / 60 if win_resets else 300
            horizon = min(slot_minutes_left(now), win_left)
            workers = plan_workers(workers, rate, rooms["window"], horizon, minutes)
            if not workers:
                log({**entry, "go": False, "reason": "no safe window room for a step"})
                return 0
        log({**entry, "minutes": round(minutes, 1), "workers": workers, "rate": round(rate, 4)})
        rc = run_step(round(minutes, 1), workers)
        steps += 1
        # Measure what the step cost, unless the window rolled over during it.
        try:
            _, _, after, after_resets = read_usage()
        except RuntimeError:
            after = None
        if after is not None and after_resets == win_resets and rc in (0, 2):
            measured = max(0.0, after - window) / (workers * minutes)
            if slot == "day" and measured > ACTIVE_FACTOR * rate:
                log({"go": False, "reason": "day: plan in use by someone else", "steps": steps,
                     "window": after, "rate_seen": round(measured, 4)})
                return 0
            rate = clamp_rate((rate + measured) / 2)  # ease toward it, never jump
        if rc == 2:
            log({"go": False, "reason": "extraction hit a usage limit", "steps": steps})
            return 0
        if rc != 0:
            log({"go": False, "reason": "extraction exit %d" % rc, "steps": steps})
            return 1


if __name__ == "__main__":
    sys.exit(main())
