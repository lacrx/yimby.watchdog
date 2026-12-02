#!/usr/bin/env python3
"""
Pipeline doctor — post-run diagnostics and self-healing.

Analyzes nightly pipeline logs, identifies errors, applies safe fixes,
and tracks its own effectiveness across runs.

Usage:
    python pipeline_doctor.py              # diagnose + fix
    python pipeline_doctor.py --dry-run    # diagnose only, no fixes
    python pipeline_doctor.py --history    # show diagnosis history

Called automatically at end of civic-pipeline. Can also run standalone.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from bisect import bisect_left
from datetime import datetime, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).parent
sys.path.insert(0, str(REPO_ROOT))
from civic_utils import (load_agencies, all_docs_dirs, agency_data_dir,
                         agency_docs_dir, agency_meetings_dir, normalize_date,
                         escribe_blocked_until, claude_p_command, permit_jsonl_files)
try:
    from civic_utils import RECHECK_DAYS
except ImportError:  # civic_utils builder not landed yet
    RECHECK_DAYS = 90
try:
    from transforms.triage import predict_relevance
except ImportError:
    predict_relevance = None
try:
    # Real eligibility check (validates src_size etc). Import is side-effect free.
    from transforms.extract_structured import has_skip_marker as _has_skip_marker
except ImportError:
    _has_skip_marker = None
# scripts/ is not a package, so it goes on the path the same way its own modules do it.
sys.path.insert(0, str(REPO_ROOT / "scripts"))
try:
    import alert_triage
except ImportError:  # triage not landed yet; the doctor still diagnoses
    alert_triage = None

DATA_DIR = REPO_ROOT / "data"
STRUCTURED_DIR = DATA_DIR / "structured"
DIAGNOSIS_LOG = DATA_DIR / "pipeline-doctor.jsonl"
EXTRACTION_LOG = DATA_DIR / "structured-extraction.log"
PIPELINE_LOG = DATA_DIR / "pipeline-cron.log"
ERRORS_LOG = DATA_DIR / "pipeline" / "errors.jsonl"
PREFLIGHT_HEALTH = DATA_DIR / "preflight-health.json"

SAFE_SKIP_REASONS = {
    "repeated_auth_blocker": "File blocks extraction repeatedly via auth errors on chunking",
    "oversized_non_meeting": "Enormous file with no meeting content (plans, drawings, schedules)",
    "repeated_failure": "Failed extraction 3+ consecutive runs with no progress",
}

MAX_SOURCE_SIZE_FOR_SKIP = 2_000_000  # 2MB — anything bigger is almost certainly not meeting text
RUN_WINDOW_DAYS = 7  # window for zero-extraction run counting
DATE_BACKFILL_TIMEOUT_SEC = 300  # per-agency cap on a granicus archive backfill
DATE_BACKFILL_BUDGET_SEC = 600   # total backfill spend per doctor run
CADENCE_QUIET_DAYS = 21  # regular-cadence agencies silent longer than this are flagged


def read_tail(path, lines=500):
    """Read last N lines of a file."""
    if not path.exists():
        return []
    with open(path) as f:
        all_lines = f.readlines()
    return all_lines[-lines:]


def get_extraction_errors(log_lines):
    """Parse extraction log for error patterns."""
    errors = {
        "auth_errors": [],
        "rate_limits": [],
        "timeouts": [],
        "json_parse": [],
        "failures": [],
        "circuit_breakers": [],
        "terminated": [],
        "session_limit_hits": [],
    }

    blocking_file = None
    i = 0
    while i < len(log_lines):
        line = log_lines[i].strip()

        if "Auth error" in line:
            # Look back for the filename
            for j in range(max(0, i - 5), i):
                m = re.search(r'\] (.+\.txt)', log_lines[j])
                if m:
                    errors["auth_errors"].append(m.group(1))
                    break

        elif "Rate limit" in line or "rate limit" in line:
            errors["rate_limits"].append(line)

        elif "timed out" in line:
            for j in range(max(0, i - 3), i):
                m = re.search(r'\] (.+\.txt)', log_lines[j])
                if m:
                    errors["timeouts"].append(m.group(1))
                    break

        elif "JSON parse error" in line:
            for j in range(max(0, i - 3), i):
                m = re.search(r'\] (.+\.txt)', log_lines[j])
                if m:
                    errors["json_parse"].append(m.group(1))
                    break

        elif line == "FAILED":
            for j in range(max(0, i - 3), i):
                m = re.search(r'\] (.+\.txt)', log_lines[j])
                if m:
                    errors["failures"].append(m.group(1))
                    break

        elif "Circuit breaker" in line:
            errors["circuit_breakers"].append(line)

        elif "Terminated" in line:
            errors["terminated"].append(line)

        elif "session limit" in line.lower() or "hit your session limit" in line.lower():
            for j in range(max(0, i - 8), i):
                m = re.search(r'\] (.+\.txt)', log_lines[j])
                if m:
                    errors["session_limit_hits"].append(m.group(1))
                    break

        i += 1

    return errors


def get_structured_failures():
    """The latest run's failures, read from errors.jsonl rather than parsed out of text.

    This is the structured sibling of get_pipeline_errors, which reconstructs
    the same facts with a regex over pipeline-cron.log. The text parse stays:
    it covers runs older than errors.jsonl, and it computes things the records
    do not carry (phase durations, overlapping runs, zero-extraction streaks).

    Each returned agency carries its fixture paths, which is what makes a
    failure replayable instead of merely counted.
    """
    out = {"run_id": None, "agencies": {}, "fixtures": [], "total": 0,
           "quarantined": [], "requests": {}}
    records = []
    try:
        with open(ERRORS_LOG) as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    records.append(json.loads(line))
                except ValueError:
                    continue  # a half-written line is not a reason to fail
    except OSError:
        return out
    if not records:
        return out

    run = records[-1].get("run_id")
    out["run_id"] = run
    for rec in records:
        if rec.get("run_id") != run:
            continue
        slug = rec.get("agency") or "(pipeline)"
        # One eTRAKiT request that failed (an `item` record from
        # scrapers/etrakit.py). The scraper itself decides whether those add
        # up to a loss and exits nonzero if so, which arrives here as a
        # separate phase-failure record. Counted apart so a single timeout
        # does not read as "<agency> failed".
        if rec.get("item") and str(rec.get("phase", "")).startswith("etrakit "):
            out["requests"].setdefault(slug, []).append(rec)
            continue
        out["agencies"].setdefault(slug, []).append(rec)
        out["total"] += 1
        if rec.get("fixture"):
            out["fixtures"].append(rec["fixture"])

    # preflight-health.json already owns consecutive_failures and quarantine.
    # Join against it rather than counting failures a second way here.
    try:
        health = json.loads(PREFLIGHT_HEALTH.read_text())
    except (OSError, json.JSONDecodeError):
        health = {}
    out["quarantined"] = sorted(
        slug for slug in out["agencies"]
        if (health.get(slug) or {}).get("quarantined")
    )
    return out


def get_pipeline_errors(log_lines, now=None):
    """Parse pipeline cron log for phase-level errors.

    zero_extraction_runs counts CONSECUTIVE "No new extractions" lines at the
    end of the log, within RUN_WINDOW_DAYS of `now`. A productive run resets
    the count: runs that produce nothing because the queue is already drained
    are normal, and scattered zeros among productive runs are not a stall.
    Only an unbroken streak of them is.
    """
    now = now or datetime.now()
    window_start = now - timedelta(days=RUN_WINDOW_DAYS)
    errors = {
        "terminated_phases": [],
        "failed_phases": [],
        "zero_extraction_runs": 0,
        "last_productive_run": None,
        "timed_out_phases": [],
        "command_not_found": [],
        "overlapping_runs": [],
        "phase_durations": [],
    }

    current_date = None
    last_start = None
    last_complete = None
    phase_start = None
    phase_label = None

    for line in log_lines:
        line = line.strip()

        ts_m = re.match(r'\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]', line)
        ts = None
        if ts_m:
            try:
                ts = datetime.strptime(ts_m.group(1), '%Y-%m-%d %H:%M:%S')
            except ValueError:
                pass

        date_m = re.match(r'\[(\d{4}-\d{2}-\d{2})', line)
        if date_m:
            current_date = date_m.group(1)

        if "Starting civic pipeline" in line and ts:
            if last_start and not last_complete:
                errors["overlapping_runs"].append(
                    f"Run started {ts_m.group(1)} while previous run (started {last_start.strftime('%Y-%m-%d %H:%M')}) never completed"
                )
            last_start = ts
            last_complete = None

        if "Pipeline complete" in line and ts:
            last_complete = ts

        if "timed out" in line:
            errors["timed_out_phases"].append(line)

        if "command not found" in line:
            errors["command_not_found"].append(line)

        if "Terminated" in line:
            errors["terminated_phases"].append(current_date or "unknown")

        if "failed" in line.lower() and "continuing" in line.lower():
            errors["failed_phases"].append(line)

        if "No new extractions" in line and ts and ts >= window_start:
            errors["zero_extraction_runs"] += 1

        # civic-pipeline logs "Extractions: X hot + Y cold = Z total."; the old
        # "New extractions: N" form is kept for older log lines.
        ext_m = re.search(r'Extractions: (\d+) hot \+ (\d+) cold = (\d+) total', line)
        if (ext_m and int(ext_m.group(3)) > 0) or re.search(r'New extractions: \d+', line):
            errors["last_productive_run"] = current_date
            errors["zero_extraction_runs"] = 0  # streak broken

        # Track phase durations
        fetch_start_m = re.search(r'Fetching (.+?)\.\.\.', line)
        if fetch_start_m and ts:
            if phase_start and phase_label:
                duration = (ts - phase_start).total_seconds()
                errors["phase_durations"].append((phase_label, duration, phase_start.strftime('%Y-%m-%d')))
            phase_label = fetch_start_m.group(1)
            phase_start = ts

        fetch_done_m = re.search(r'(.+?) fetch done', line) or re.search(r'(.+?) done', line)
        if fetch_done_m and ts and phase_start:
            duration = (ts - phase_start).total_seconds()
            errors["phase_durations"].append((phase_label or fetch_done_m.group(1), duration, phase_start.strftime('%Y-%m-%d')))
            phase_start = None
            phase_label = None

    return errors


def find_blocking_files():
    """Find files that repeatedly block extraction via auth errors on their own chunks.

    Only flags a file if it was being actively chunked when the auth error hit —
    small files that happened to be next in queue after an auth failure are not blockers.
    """
    if not EXTRACTION_LOG.exists():
        return []

    lines = read_tail(EXTRACTION_LOG, 2000)
    auth_files = {}
    for i, line in enumerate(lines):
        if "Auth error" not in line:
            continue
        # Walk backwards to find the file AND confirm it was chunked
        fname = None
        was_chunked = False
        for j in range(max(0, i - 8), i):
            prev = lines[j].strip()
            if "Chunking:" in prev:
                was_chunked = True
            m = re.search(r'\] (.+\.txt)', prev)
            if m:
                fname = m.group(1)
        if fname and was_chunked:
            auth_files[fname] = auth_files.get(fname, 0) + 1

    return [(f, count) for f, count in auth_files.items() if count >= 2]


def find_oversized_files():
    """Find source files that are too large and likely not meeting content."""
    oversized = []
    for slug, cfg in load_agencies().items():
        if cfg.get("tally_only"):
            continue  # never extracted, so size is irrelevant
        docs_dir = agency_docs_dir(slug)
        if not docs_dir.exists():
            continue
        for f in docs_dir.glob("*.txt"):
            if f.stat().st_size > MAX_SOURCE_SIZE_FOR_SKIP:
                skip_path = f.with_suffix(f.suffix + ".skip")
                split_path = f.with_suffix(f.suffix + ".split")
                json_path = STRUCTURED_DIR / (f.stem + ".json")
                if not skip_path.exists() and not split_path.exists() and not json_path.exists():
                    oversized.append((f, f.stat().st_size))
    return oversized


def check_auth_health():
    """Check if claude -p is currently authenticated."""
    cmd, env = claude_p_command()
    try:
        result = subprocess.run(
            cmd,
            input="Reply with exactly: OK",
            capture_output=True, text=True, timeout=30,
            env=env,
        )
        combined = (result.stdout + result.stderr).lower()
        if "invalid authentication" in combined or "401" in combined or "403" in combined:
            return "broken"
        if "session limit" in combined or "rate limit" in combined:
            return "rate_limited"
        if result.returncode == 0 and "ok" in result.stdout.lower():
            return "healthy"
        return "unknown"
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return "unavailable"


def _load_doc_dates(slug):
    """Return {filename: meeting_date} from an agency's doc-index.json."""
    try:
        data = json.loads((agency_data_dir(slug) / "doc-index.json").read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    return {k: (v or {}).get("meeting_date", "") for k, v in data.get("documents", {}).items()}


def count_remaining():
    """Count files the extractor would actually pick up.

    Mirrors extract_structured eligibility: skips .skip/.split markers,
    tally_only agencies, and forward_only docs dated before enabled_date
    (or undated, which the hot queue never takes), docs with a valid .skip
    marker (extract_structured.has_skip_marker when importable), and docs the
    rule-based triage (transforms.triage.predict_relevance, the same call
    extract_structured makes) would skip.
    """
    remaining, _ = _count_remaining()
    return remaining


def _count_remaining():
    """Return (remaining, triage_skipped_count)."""
    triage_skipped = 0
    extracted = set(f.stem for f in STRUCTURED_DIR.glob("*.json"))
    remaining = []
    for slug, cfg in load_agencies().items():
        if cfg.get("tally_only"):
            continue
        docs_dir = agency_data_dir(slug) / "documents"
        if not docs_dir.exists():
            continue
        forward_from = cfg.get("enabled_date", "") if cfg.get("forward_only") else None
        dates = _load_doc_dates(slug) if forward_from is not None else {}
        for f in docs_dir.glob("*.txt"):
            if f.stem in extracted:
                continue
            if _has_skip_marker is not None:
                if _has_skip_marker(f):
                    continue
            elif f.with_suffix(".txt.skip").exists() or f.with_suffix(".txt.split").exists():
                continue
            if forward_from is not None:
                d = dates.get(f.name, "")
                if not d or d < forward_from:
                    continue
            if predict_relevance is not None:
                try:
                    extract, _prob = predict_relevance(f.read_text(errors="replace"), f.name)
                except OSError:
                    extract = True
                if not extract:
                    triage_skipped += 1
                    continue
            remaining.append(f)
    return remaining, triage_skipped


def _newest_meeting_row(slug):
    """Newest date across an agency's meeting rows, including cancelled rows and
    meetings still in the future. Ghost rows (stale, superseded) do not count.

    Documents alone cannot tell a blocked scraper from a quiet council: a cancelled
    meeting files no packet, and a scheduled one is dated ahead of today, so both
    read as silence. A fresh meeting row is proof the listing was reached.
    """
    meetings_dir = agency_meetings_dir(slug)
    if not meetings_dir.exists():
        return ""
    newest = ""
    for mdir in meetings_dir.iterdir():
        mf = mdir / "meeting.json"
        if not mf.exists():
            continue
        try:
            m = json.loads(mf.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(m, dict) or m.get("stale") or m.get("superseded_by"):
            continue
        d = normalize_date(m.get("date", "")) if m.get("date") else None
        if d and d > newest:
            newest = d
    return newest


_CANCELLED_PREFIX_RE = re.compile(r"^\s*cancell?ed\s*[-–:]\s*", re.I)


def _normalize_body(name):
    """A meeting body name reduced for comparison: lowercased, outer space gone,
    and a listing's own "Canceled - " prefix stripped (Coronado writes one)."""
    return _CANCELLED_PREFIX_RE.sub("", (name or "").strip().lower())


def _body_matches(bodies, row_body):
    """Does a stored row's body name match one of an agency's configured bodies?

    Containment, not equality, because nine of the twenty-two agencies store the
    city's name inside the body ("City of La Mesa Planning Commission" against a
    configured "Planning Commission") and six platforms prefix it. Measured on
    2026-11-23: equality matched zero rows for chula_vista, national_city,
    imperial_beach, la_mesa, coronado, lemon_grove, nctd, sandag and sdcounty, so
    the empty-meetings finding below had been dead for all nine. Containment
    matches 233 in-window meetings across every agency, and NCTD's configured
    names were wrong in a different way and are corrected in agencies.yaml.
    """
    body = _normalize_body(row_body)
    if not body:
        return False
    return any(b == body or b in body for b in bodies)


def _advertises_document(m):
    """Does a meeting row point at a document the pipeline could have downloaded?

    A row with no document URL at all is the source publishing nothing, which is
    not a scraper failure and not actionable here, and two La Mesa Planning
    Commission rows carry a null `agenda_url`. NCTD's 2026-11-19 board row was
    the example until 2026-12-01, when it turned out NCTD had uploaded that
    packet on 2026-11-13 without linking it. `scrapers/nctd.py` now looks such
    packets up in the WordPress media library, so a source that uploads without
    linking has to be handled in its scraper; this check cannot see it. A meeting-page link is not a document, so `detail_url`,
    `folder_url` and `escribe_meeting_url` deliberately do not count here.

    Cost: a scraper that breaks by dropping document URLs from rows it still
    parses becomes invisible to this check. `find_empty_listings` and the
    document-age rule in `find_stale_agencies` are what cover that shape.
    """
    if m.get("pdf_url") or m.get("agenda_url") or m.get("minutes_url"):
        return True
    return bool([d for d in (m.get("documents") or []) if d])


PERMIT_STALE_DAYS = 14


def _parse_applied(value):
    """An `applied` field as a date: eTRAKiT writes M/D/YYYY, ArcGIS YYYY-MM-DD."""
    for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(value)[:10], fmt).date()
        except ValueError:
            continue
    return None


def find_stale_permits(today=None):
    """Permit agencies whose newest applied permit is older than `stale_days`.

    The backstop under every exit code. Whatever the city does to its permit
    system (a new host, a new firewall, a copy that answers with old data, a
    feed that stops updating), the effect we care about is the same: no new
    permits arrive. Carlsbad's ArcGIS feed stopped on 2024-01-14 and every run
    since has logged "0 new permits" without an error, which no other check
    could see.

    `permits.stale_days` in agencies.yaml overrides the default. A
    `permits.known_stale` reason turns the finding into a printed note, for a
    source we know is dead and have decided to keep.

    Returns [(slug, name, newest_or_never, age_days_or_None, known_reason)].
    """
    today = today or datetime.now().date()
    out = []
    for slug, cfg in load_agencies().items():
        permits = cfg.get("permits")
        if not permits:
            continue
        newest = None
        for path in permit_jsonl_files(slug, "permits"):
            try:
                with open(path) as fh:
                    for line in fh:
                        try:
                            d = _parse_applied(json.loads(line).get("applied", ""))
                        except ValueError:
                            continue
                        if d and d <= today and (newest is None or d > newest):
                            newest = d
            except OSError:
                continue
        try:
            limit = int(permits.get("stale_days") or PERMIT_STALE_DAYS)
        except (TypeError, ValueError):
            limit = PERMIT_STALE_DAYS
        age = (today - newest).days if newest else None
        if age is None or age > limit:
            out.append((slug, cfg.get("name", slug), newest.isoformat() if newest else "never",
                        age, permits.get("known_stale")))
    return out


def find_stale_agencies(max_age_days=30):
    """Agencies that stopped producing dated meeting documents.

    Catches scrapers that run without errors but stop producing documents
    (blocked downloads, moved sites, dead DNS). Two rules, one result list:
      - no dated document in max_age_days (any agency), or
      - cadence: the agency historically meets at least every 3 weeks (median
        gap between distinct meeting dates over the prior year <= 21 days)
        yet its newest meeting is older than CADENCE_QUIET_DAYS. This covers
        agencies whose data model cannot show per-meeting gaps.

    `doc_stale_days` in agencies.yaml overrides max_age_days for one agency,
    because the 30-day default assumes a body that files documents monthly or
    oftener, and two agencies here do not. Measured over the prior year on
    2026-11-23: NCTD's largest healthy gap between dated documents is 56 days
    (median 28) and the Coastal Commission's is 133 (median 48), since the CCC
    scraper stores only the items relevant to this jurisdiction, 6 in all of
    2026. Both tripped this rule on 2026-11-22 while scraping correctly, and the
    finding reads "scraper may be blocked or broken", so the alert said the
    opposite of the truth. The per-meeting check in the empty-meetings finding
    is what covers these two inside the window.

    Returns [(name, newest_date_or_never, reason)].
    """
    today_d = datetime.now().date()
    quiet_cutoff = (today_d - timedelta(days=CADENCE_QUIET_DAYS)).isoformat()
    today = today_d.isoformat()
    stale = []
    for slug, cfg in load_agencies().items():
        dates = sorted({d for d in _load_doc_dates(slug).values() if d and d <= today})
        newest = dates[-1] if dates else ""
        name = cfg.get("name", slug)
        try:
            agency_max_age = int(cfg.get("doc_stale_days") or max_age_days)
        except (TypeError, ValueError):
            agency_max_age = max_age_days
        cutoff = (today_d - timedelta(days=agency_max_age)).isoformat()
        if newest < cutoff:
            stale.append((name, newest or "never", "no dated meeting document"))
            continue
        if newest < quiet_cutoff:
            year_ago = (datetime.strptime(newest, "%Y-%m-%d").date() - timedelta(days=365)).isoformat()
            hist = [datetime.strptime(d, "%Y-%m-%d").date() for d in dates if d >= year_ago]
            gaps = sorted((b - a).days for a, b in zip(hist, hist[1:]))
            if len(gaps) >= 4 and gaps[len(gaps) // 2] <= CADENCE_QUIET_DAYS:
                # A meeting row newer than the quiet cutoff — a cancellation, or a
                # meeting already on the calendar — means the listing was read fine
                # and the gap belongs to the council, not the scraper.
                if _newest_meeting_row(slug) > quiet_cutoff:
                    continue
                stale.append((name, newest,
                              f"normally meets every ~{gaps[len(gaps) // 2]}d but silent >{CADENCE_QUIET_DAYS}d"))
    return stale


def _latest_run_lines(lines):
    """Slice of pipeline log lines from the last 'Starting civic pipeline' on."""
    start = 0
    for i, line in enumerate(lines):
        if "Starting civic pipeline" in line:
            start = i
    return lines[start:]


def find_phase_errors(lines):
    """`[local] ERROR:` lines (civic-pipeline phase failures) in the latest run."""
    return [l.strip() for l in _latest_run_lines(lines)
            if re.search(r'\] \[[^\]]+\] ERROR:', l)]


def find_cf_bypass_failures():
    """`cf_bypass: FAIL` lines from the latest eScribe-agency watch.log runs and the
    latest escribe-sweep run (they are not written to pipeline-cron.log)."""
    hits = []
    for slug, cfg in load_agencies().items():
        if cfg.get("platform") not in ("escribe", "solana_drupal"):
            continue
        lines = read_tail(agency_data_dir(slug) / "watch.log", 200)
        start = 0
        for i, l in enumerate(lines):
            if l.startswith(("Fetching ", "Resuming from", "Scanning ")):
                start = i
        hits += [l.strip() for l in lines[start:] if "cf_bypass: FAIL" in l]
    sweep = read_tail(DATA_DIR / "escribe-sweep.log", 300)
    dones = [i for i, l in enumerate(sweep) if l.rstrip().endswith("[escribe-sweep] Done.")]
    start = dones[-2] + 1 if len(dones) >= 2 else 0
    hits += [l.strip() for l in sweep[start:] if "cf_bypass: FAIL" in l]
    return hits


def find_empty_listings():
    """Agencies whose latest watch.log run reports `listing parsed 0 meetings`."""
    hits = []
    for slug, cfg in load_agencies().items():
        lines = read_tail(agency_data_dir(slug) / "watch.log", 200)
        start = 0
        for i, l in enumerate(lines):
            if l.startswith(("Fetching ", "Resuming from", "Scanning ")):
                start = i
        if any("listing parsed 0 meetings" in l for l in lines[start:]):
            hits.append(cfg.get("name", slug))
    return hits


def build_autofix_prompt(findings, extraction_log_lines, pipeline_log_lines):
    """Build a prompt for claude -p to diagnose and fix pipeline issues."""
    # Gather recent error context — broad keyword set to capture operational issues
    error_keywords = [
        "Error", "FAILED", "Traceback", "not found", "Module",
        "session limit", "rate limit", "exit code", "timed out",
        "retrying", "Circuit breaker", "JSON parse error",
        "Stopping", "WARNING", "broken",
    ]
    error_context = []
    for line in extraction_log_lines[-100:]:
        line = line.strip()
        if any(kw.lower() in line.lower() for kw in error_keywords):
            error_context.append(line)

    for line in pipeline_log_lines[-50:]:
        line = line.strip()
        if any(kw.lower() in line.lower() for kw in error_keywords):
            error_context.append(line)

    # Identify files likely involved
    involved_files = set()
    for line in error_context:
        match = re.search(r'File "([^"]+)"', line)
        if match:
            involved_files.add(match.group(1))
        for script in ["extract-backlog", "civic-pipeline",
                       "extract_structured.py", "meeting_merge.py", "monthly_rollup.py"]:
            if script in line:
                if "/" not in script:
                    involved_files.add(str(REPO_ROOT / "transforms" / script) if ".py" in script else str(REPO_ROOT / script))
                else:
                    involved_files.add(script)

    # Always include extract_structured.py for extraction-related findings
    extraction_keywords = ["extract", "JSON parse", "session limit", "throughput", "chunking"]
    if any(kw.lower() in f.lower() for f in findings for kw in extraction_keywords):
        involved_files.add(str(REPO_ROOT / "transforms" / "extract_structured.py"))

    # Read involved files for context — focus on the functions that matter
    file_contents = {}
    for fpath in list(involved_files)[:5]:
        try:
            content = Path(fpath).read_text()
            if len(content) > 8000:
                content = content[:8000] + "\n... (truncated)"
            file_contents[fpath] = content
        except Exception:
            pass

    prompt_parts = [
        "You are a pipeline maintenance agent. The civic monitoring pipeline had issues on its last run.",
        "Your job: diagnose the root cause and fix it by editing the relevant files.",
        "",
        "## Findings (unresolved)",
        "",
    ]
    for f in findings:
        prompt_parts.append(f"- {f}")

    prompt_parts.append("")
    prompt_parts.append("## Error log context (recent)")
    prompt_parts.append("")
    for line in error_context[-50:]:
        prompt_parts.append(f"  {line}")

    if file_contents:
        prompt_parts.append("")
        prompt_parts.append("## Involved files")
        for fpath, content in file_contents.items():
            prompt_parts.append(f"\n### {fpath}")
            prompt_parts.append(f"```\n{content}\n```")

    prompt_parts.append("")
    prompt_parts.append("## Instructions")
    prompt_parts.append("")
    prompt_parts.append("1. Diagnose the root cause of each finding.")
    prompt_parts.append("2. Fix the issue by editing the relevant file(s).")
    prompt_parts.append("3. Common root causes to check:")
    prompt_parts.append("   - Session/rate limit messages in stdout not being detected (only stderr checked)")
    prompt_parts.append("   - Oversized documents burning entire session budgets via too many chunks")
    prompt_parts.append("   - JSON output not being parsed correctly (missing --json-schema flag, broken fence stripping)")
    prompt_parts.append("   - Retry loops that never terminate on persistent errors")
    prompt_parts.append("   - Files that repeatedly fail but never get skip-markered")
    prompt_parts.append("4. If you cannot fix it (e.g., needs human auth, external service down), explain what's wrong and what the human should do.")
    prompt_parts.append(f"5. Working directory: {REPO_ROOT}")
    prompt_parts.append("6. Do not run the full pipeline — just fix the code/config issue.")
    prompt_parts.append("7. Test your fix with a minimal command if possible.")

    return "\n".join(prompt_parts)


_CLOSED_RE = re.compile(r"closed", re.I)
# How many closed-session meetings an agency needs on record before "this site
# never posts closed-session documents" is a conclusion rather than a coincidence.
CLOSED_EVIDENCE_MIN = 5


def _is_closed_session(m):
    return bool(_CLOSED_RE.search((m.get("body") or "") + " " + (m.get("title") or "")))


def _docs_for(doc_names, meeting_id):
    """Names in the sorted doc list that belong to meeting_id."""
    prefix = meeting_id + "-"
    k = bisect_left(doc_names, prefix)
    out = []
    while k < len(doc_names) and doc_names[k].startswith(prefix):
        out.append(doc_names[k])
        k += 1
    return out


def _closed_sessions_undocumented(rows, doc_names):
    """True if this agency has never published a closed-session document.

    Some sites post a short closed-session agenda and some post nothing at
    all, so counting the second kind as a coverage gap is noise. A hardcoded
    rule would be wrong either way (Encinitas 0/23 and Coronado 0/6 have
    never posted one; San Marcos 78 and Solana Beach 21 regularly do), so
    decide per agency from its own history and require real evidence.
    """
    closed = 0
    for mid, m in rows:
        if not _is_closed_session(m):
            continue
        closed += 1
        if _docs_for(doc_names, mid):
            return False  # one counterexample settles it
    return closed >= CLOSED_EVIDENCE_MIN


_backfill_spent = 0.0  # seconds of date-backfill used by the current diagnose() run


def _row_in_coverage_scope(m, bodies):
    """Mirror the coverage check's row filter so undated counts stay comparable."""
    if not isinstance(m, dict):
        return False
    if (m.get("cancelled") or m.get("superseded_by")
            or m.get("stale") or m.get("no_assets")):
        return False
    if bodies and (m.get("body") or "").strip().lower() not in bodies:
        return False
    return True


def count_undated_rows(slug, bodies):
    """Count in-scope meeting rows whose date is missing or unparseable."""
    meetings_dir = agency_meetings_dir(slug)
    if not meetings_dir.exists():
        return 0
    undated = 0
    for mdir in meetings_dir.iterdir():
        mf = mdir / "meeting.json"
        if not mf.exists():
            continue
        try:
            m = json.loads(mf.read_text())
        except (json.JSONDecodeError, OSError):
            continue
        if not _row_in_coverage_scope(m, bodies):
            continue
        if not (m.get("date") and normalize_date(m.get("date", ""))):
            undated += 1
    return undated


def heal_undated_rows(slug, cfg, bodies, undated, diagnosis, dry_run):
    """Backfill missing meeting dates so undated rows rejoin the coverage check.

    Granicus rows can be healed from the ViewPublisher archive (or from dated
    document filenames); other platforms have no backfill path yet, so they
    stay a plain finding.
    """
    label = cfg.get("name", slug)
    base = f"{label}: {undated} meeting row(s) have no parseable date"

    if cfg.get("platform") != "granicus":
        finding = f"{base} (excluded from coverage check)"
        diagnosis["findings"].append(finding)
        print(f"  FINDING: {finding}")
        return

    if dry_run:
        finding = f"{base} (would run granicus.py backfill-dates --agency {slug})"
        diagnosis["findings"].append(finding)
        print(f"  FINDING: {finding}")
        return

    global _backfill_spent
    remaining = DATE_BACKFILL_BUDGET_SEC - _backfill_spent
    if remaining < 30:
        finding = f"{base} (backfill budget spent this run; deferred to next run)"
        diagnosis["findings"].append(finding)
        print(f"  FINDING: {finding}")
        return
    timeout = min(DATE_BACKFILL_TIMEOUT_SEC, remaining)

    print(f"  BACKFILL: {label} — {undated} undated row(s), healing from archive...")
    started = time.monotonic()
    try:
        result = subprocess.run(
            ["python3", "scrapers/granicus.py", "backfill-dates", "--agency", slug],
            capture_output=True, text=True, timeout=timeout, cwd=str(REPO_ROOT),
        )
    except subprocess.TimeoutExpired:
        _backfill_spent += time.monotonic() - started
        finding = f"{base}; backfill timed out ({timeout:.0f}s)"
        diagnosis["findings"].append(finding)
        print(f"  BACKFILL TIMEOUT: {label}")
        return
    _backfill_spent += time.monotonic() - started

    if result.returncode != 0:
        err_tail = (result.stderr or result.stdout or "").strip()[-200:]
        finding = f"{base}; backfill failed (exit {result.returncode}): {err_tail}"
        diagnosis["findings"].append(finding)
        print(f"  BACKFILL FAILED: {label} — {err_tail}")
        return

    left = count_undated_rows(slug, bodies)
    healed = undated - left
    if healed > 0:
        fix = f"{label}: backfilled dates on {healed} meeting row(s)"
        diagnosis["fixes_applied"].append(fix)
        print(f"  FIX: {fix}")
    if left > 0:
        finding = (f"{label}: {left} meeting row(s) still have no parseable date "
                   f"after backfill (not in archive, no dated documents)")
        diagnosis["findings"].append(finding)
        print(f"  FINDING: {finding}")


def diagnose(dry_run=False):
    """Run full diagnosis and apply safe fixes."""
    global _backfill_spent
    _backfill_spent = 0.0
    now = datetime.now()
    diagnosis = {
        "timestamp": now.isoformat(),
        "findings": [],
        "fixes_applied": [],
        "recommendations": [],
        "stats": {},
    }

    print(f"[doctor] Pipeline diagnosis — {now.strftime('%Y-%m-%d %H:%M')}")
    print()

    # 1. Check extraction log errors
    ext_lines = read_tail(EXTRACTION_LOG, 1000)
    ext_errors = get_extraction_errors(ext_lines)

    # 2. Check pipeline log
    pipe_lines = read_tail(PIPELINE_LOG, 200)
    pipe_errors = get_pipeline_errors(pipe_lines, now)
    # Run counting needs the whole time window, not the last 200 lines.
    all_pipe_lines = read_tail(PIPELINE_LOG, 50000)
    run_stats = get_pipeline_errors(all_pipe_lines, now)
    pipe_errors["zero_extraction_runs"] = run_stats["zero_extraction_runs"]
    pipe_errors["last_productive_run"] = run_stats["last_productive_run"]

    # 2b. Structured failure records. Authoritative for "what failed" when
    # present; the text parse above still owns timing and run shape.
    struct_failures = get_structured_failures()

    # 3. Find blocking files
    blockers = find_blocking_files()

    # 4. Find oversized files
    oversized = find_oversized_files()

    # 5. Count remaining
    remaining, triage_skipped = _count_remaining()

    # 6. Check auth
    auth_status = check_auth_health()

    # 7. Load extraction failure state
    failure_state_path = STRUCTURED_DIR / "extraction-failures.json"
    failure_state = {}
    if failure_state_path.exists():
        try:
            failure_state = json.loads(failure_state_path.read_text())
        except (json.JSONDecodeError, OSError):
            pass
    failing_files = {k: v for k, v in failure_state.items() if v.get("fail_count", 0) >= 2}

    # ─── Report ───

    diagnosis["stats"] = {
        "remaining_files": len(remaining),
        "triage_skipped": triage_skipped,
        "auth_status": auth_status,
        "zero_extraction_runs_recent": pipe_errors["zero_extraction_runs"],
        "last_productive_run": pipe_errors["last_productive_run"],
        "blocking_files": len(blockers),
        "oversized_files": len(oversized),
        "failing_extractions": len(failing_files),
        "timed_out_phases": len(pipe_errors["timed_out_phases"]),
        "overlapping_runs": len(pipe_errors["overlapping_runs"]),
        "command_not_found": len(pipe_errors["command_not_found"]),
        "structured_run_id": struct_failures["run_id"],
        "structured_failures": struct_failures["total"],
        "failed_agencies": len(struct_failures["agencies"]),
        "failure_fixtures": len(struct_failures["fixtures"]),
    }

    if triage_skipped:
        print(f"  Remaining files:     {len(remaining)} relevant "
              f"({len(remaining) + triage_skipped} unextracted, {triage_skipped} triage-skip)")
    else:
        print(f"  Remaining files:     {len(remaining)}")
    print(f"  Auth status:         {auth_status}")
    print(f"  Failing extractions: {len(failing_files)}")
    print(f"  Last productive run: {pipe_errors['last_productive_run'] or 'unknown'}")
    print(f"  Zero-extraction runs: {pipe_errors['zero_extraction_runs']} in a row")
    if struct_failures["run_id"]:
        print(f"  Last run id:         {struct_failures['run_id']}")
        print(f"  Failed agencies:     {len(struct_failures['agencies'])} "
              f"({struct_failures['total']} records, "
              f"{len(struct_failures['fixtures'])} replayable)")
    print()

    # ─── Finding: agencies that failed in the last run ───

    for slug, recs in sorted(struct_failures["agencies"].items()):
        phases = sorted({r.get("phase", "?") for r in recs})
        quarantined = " [quarantined]" if slug in struct_failures["quarantined"] else ""
        finding = (f"{slug} failed {len(recs)}x in run "
                   f"{struct_failures['run_id']}: {', '.join(phases)}{quarantined}")
        diagnosis["findings"].append(finding)
        print(f"  FINDING: {finding}")
        for rec in recs:
            if rec.get("fixture"):
                print(f"    replay: {rec['fixture']}")

    # Informational only: etrakit.py turns these into a phase failure itself
    # when an item keeps failing, and that is the finding that alerts.
    for slug, recs in sorted(struct_failures["requests"].items()):
        items = sorted({r["item"] for r in recs})
        print(f"  eTRAKiT request errors ({slug}): {len(recs)} across "
              f"{len(items)} item(s), retried next run: {', '.join(items[:5])}")

    # ─── Finding: Blocking files ───

    if blockers:
        for fname, count in blockers:
            # Check if already skipped
            source_path = None
            for docs_dir in all_docs_dirs():
                candidate = docs_dir / fname
                if candidate.exists():
                    source_path = candidate
                    break
            skip_path = source_path.with_suffix(source_path.suffix + ".skip") if source_path else None

            if skip_path and skip_path.exists():
                continue  # already handled

            finding = f"File '{fname}' blocked extraction {count} times via auth/chunk errors"
            diagnosis["findings"].append(finding)
            print(f"  FINDING: {finding}")

            if not dry_run and source_path and source_path.exists() and skip_path:
                skip_path.write_text(json.dumps({
                    "reason": "repeated_auth_blocker",
                    "skipped_at": now.isoformat(),
                    "skipped_by": "pipeline_doctor",
                    "block_count": count,
                }))
                fix = f"Skipped '{fname}' — blocked extraction {count} times"
                diagnosis["fixes_applied"].append(fix)
                print(f"  FIX: {fix}")

    # ─── Finding: JSON parse error rate ───

    json_parse_count = len(ext_errors["json_parse"])
    if json_parse_count > 5:
        finding = f"JSON parse errors: {json_parse_count} in recent extraction log — check --json-schema support"
        diagnosis["findings"].append(finding)
        print(f"  FINDING: {finding}")
        diagnosis["recommendations"].append(
            "High JSON parse error rate suggests --json-schema flag may not be working. "
            "Run: claude -p --json-schema '{\"type\":\"object\"}' <<< 'test' to verify."
        )

    # ─── Finding: Oversized files ───

    if oversized:
        from transforms.extract_structured import split_oversized_doc

        meeting_name_signals = ["agenda", "packet", "staff_report", "minutes"]
        non_meeting_content_signals = [
            "salary schedule", "architectural plan", "plan set",
            "drawing", "specification", "bid tabulation",
            "financial statement", "investment portfolio",
        ]
        skip_name_signals = [
            "project_plans", "environmental_doc", "pavement",
            "plan_set", "architectural", "traffic_study",
            "transportation_assessment", "geotechnical",
        ]

        for fpath, size in oversized:
            name_lower = fpath.name.lower()
            text_sample = fpath.read_text()[:2000].lower()

            is_skip_name = any(s in name_lower for s in skip_name_signals)
            is_non_meeting_content = any(sig in text_sample for sig in non_meeting_content_signals)
            is_meeting_name = any(s in name_lower for s in meeting_name_signals)

            if is_skip_name or (is_non_meeting_content and not is_meeting_name):
                finding = f"Oversized non-meeting file: {fpath.name} ({size:,} bytes)"
                diagnosis["findings"].append(finding)
                print(f"  FINDING: {finding}")

                if not dry_run:
                    skip_path = fpath.with_suffix(fpath.suffix + ".skip")
                    skip_path.write_text(json.dumps({
                        "reason": "oversized_non_meeting",
                        "skipped_at": now.isoformat(),
                        "skipped_by": "pipeline_doctor",
                        "size_bytes": size,
                    }))
                    fix = f"Skipped '{fpath.name}' — {size:,} bytes, non-meeting content"
                    diagnosis["fixes_applied"].append(fix)
                    print(f"  FIX: {fix}")
            else:
                finding = f"Oversized meeting doc needs split: {fpath.name} ({size:,} bytes)"
                diagnosis["findings"].append(finding)
                print(f"  FINDING: {finding}")

                if not dry_run:
                    parts = split_oversized_doc(fpath)
                    fix = f"Split '{fpath.name}' into {parts} parts ({size:,} bytes)"
                    diagnosis["fixes_applied"].append(fix)
                    print(f"  FIX: {fix}")

    # ─── Finding: Repeatedly failing extractions ───

    if failing_files:
        for fname, info in sorted(failing_files.items(), key=lambda x: -x[1].get("fail_count", 0)):
            fc = info.get("fail_count", 0)
            last_err = info.get("last_error", "unknown")
            finding = f"Extraction failing: '{fname}' — {fc} attempts, last error: {last_err}"
            diagnosis["findings"].append(finding)
            print(f"  FINDING: {finding}")
        if any(v.get("fail_count", 0) >= 3 for v in failing_files.values()):
            diagnosis["recommendations"].append(
                "Files with 3+ failures will be auto-skipped on next extraction run"
            )

    # ─── Finding: Session limit wasted run ───

    if ext_errors["session_limit_hits"]:
        from collections import Counter
        hit_counts = Counter(ext_errors["session_limit_hits"])
        for fname, count in hit_counts.most_common():
            finding = f"Session limit hit {count} time(s) on '{fname}' — wasted cold extraction window"
            diagnosis["findings"].append(finding)
            print(f"  FINDING: {finding}")

            source_path = None
            for docs_dir in all_docs_dirs():
                candidate = docs_dir / fname
                if candidate.exists():
                    source_path = candidate
                    break

            if source_path and not dry_run:
                size = source_path.stat().st_size
                if size > 2_000_000:
                    skip_path = source_path.with_suffix(source_path.suffix + ".skip")
                    if not skip_path.exists():
                        skip_path.write_text(json.dumps({
                            "reason": "oversized_session_burner",
                            "skipped_at": now.isoformat(),
                            "skipped_by": "pipeline_doctor",
                            "size_bytes": size,
                            "session_limit_hits": count,
                        }))
                        fix = f"Skipped '{fname}' — {size:,} bytes, burned session limit {count} time(s)"
                        diagnosis["fixes_applied"].append(fix)
                        print(f"  FIX: {fix}")

    # ─── Finding: Auth broken ───

    if auth_status == "broken":
        finding = "claude -p authentication is broken — extraction will fail"
        diagnosis["findings"].append(finding)
        diagnosis["recommendations"].append("Run `claude /login` to re-authenticate")
        print(f"  FINDING: {finding}")
        print(f"  RECOMMEND: Run `claude /login` to re-authenticate")

    elif auth_status == "rate_limited":
        finding = "claude -p is rate-limited — extraction will stall until reset"
        diagnosis["findings"].append(finding)
        print(f"  FINDING: {finding}")

    # ─── Finding: agencies that stopped producing documents ───

    for name, newest, reason in find_stale_agencies():
        finding = f"{name}: {reason}; newest meeting {newest} (scraper may be blocked or broken)"
        diagnosis["findings"].append(finding)
        print(f"  FINDING: {finding}")

    for slug, name, newest, age, known in find_stale_permits():
        if known:
            print(f"  note: {name} permits stale since {newest} (known: {known})")
            continue
        finding = (f"{name}: no new permit in {age if age is not None else 'any'} days; "
                   f"newest applied {newest} (permit source moved, stale or blocked)")
        diagnosis["findings"].append(finding)
        print(f"  FINDING: {finding}")

    # ─── Finding: monthly digests behind their inputs ───
    # The rollup used to rebuild one month a night, oldest first, and logged
    # "done" while 2026-11 sat three weeks stale. Recent months are what the
    # summaries read, so name them.
    try:
        from transforms.monthly_rollup import stale_months
        stale = stale_months()
    except Exception as e:  # a broken check must not hide the rest of the diagnosis
        stale = []
        print(f"  note: monthly digest check failed: {e}")
    if stale:
        months = [m for m, _ in stale]
        shown = ", ".join(months[-5:])
        finding = (f"{len(stale)} monthly digest(s) stale against their inputs "
                   f"(latest: {shown}); monthly_rollup did not rebuild them")
        diagnosis["findings"].append(finding)
        print(f"  FINDING: {finding}")

    # ─── Finding: meetings with no documents ───

    cancel_re = re.compile(r"cancel", re.I)
    for slug, cfg in load_agencies().items():
        meetings_dir = agency_meetings_dir(slug)
        docs_dir_path = agency_docs_dir(slug)
        if not meetings_dir.exists():
            continue
        # sdcounty keys its bodies by Legistar body id, so a dict means the names
        # are the values; iterating the dict itself yields "181" and matches nothing.
        configured = cfg.get("bodies") or []
        if isinstance(configured, dict):
            configured = list(configured.values())
        bodies = {_normalize_body(b) for b in configured if isinstance(b, str)}
        bodies.discard("")
        # List the docs dir once; sorted names allow prefix lookups by bisect.
        doc_names = []
        if docs_dir_path.exists():
            doc_names = sorted(f.name for f in docs_dir_path.iterdir()
                               if f.suffix == ".txt" and f.stat().st_size > 0)
        rows = []
        for mdir in meetings_dir.iterdir():
            mf = mdir / "meeting.json"
            if not mf.exists():
                continue
            try:
                m = json.loads(mf.read_text())
            except (json.JSONDecodeError, OSError):
                continue
            if isinstance(m, dict):
                rows.append((mdir.name, m))

        skip_closed = _closed_sessions_undocumented(rows, doc_names)
        empty_count = 0
        total_past = 0
        undated = 0
        closed_skipped = 0
        unadvertised = 0
        for mid, m in rows:
            if (m.get("cancelled") or m.get("superseded_by")
                    or m.get("stale") or m.get("no_assets")):
                continue
            if bodies and not _body_matches(bodies, m.get("body")):
                continue
            if skip_closed and _is_closed_session(m):
                closed_skipped += 1
                continue  # this site has never posted a closed-session document
            norm = normalize_date(m.get("date", "")) if m.get("date") else None
            mdt = None
            if norm:
                try:
                    mdt = datetime.strptime(norm, "%Y-%m-%d")
                except ValueError:
                    pass
            if mdt is None:
                undated += 1
                continue
            age_days = (now - mdt).days
            if age_days < 7 or age_days > RECHECK_DAYS:
                continue
            mine = _docs_for(doc_names, mid)
            if mine and all(cancel_re.search(n) for n in mine):
                continue  # only doc is a cancellation notice
            if not mine and cancel_re.search(m.get("title") or ""):
                continue
            # Some scrapers record a cancellation as a documents[] entry with
            # a title and no file (civicplus does), so the notice never reaches
            # the two checks above and the meeting reads as a missing packet.
            declared = [d.get("title") or "" for d in (m.get("documents") or [])
                        if isinstance(d, dict)]
            if declared and all(cancel_re.search(t) for t in declared):
                continue
            # An agency that only files documents for items relevant to this
            # jurisdiction (the Coastal Commission scraper) records how many it
            # found. Zero relevant items means nothing to file, not a gap.
            if m.get("city_items") == 0:
                continue
            # The row itself points at no document, so there was nothing to
            # download and nobody to chase. See _advertises_document.
            if not mine and not _advertises_document(m):
                unadvertised += 1
                continue
            total_past += 1
            if not mine:
                empty_count += 1
        if empty_count > 0 and total_past > 0:
            pct = empty_count / total_past * 100
            note = f", excl. {closed_skipped} closed session(s)" if closed_skipped else ""
            if unadvertised:
                note += f", excl. {unadvertised} row(s) advertising no document"
            finding = (f"{cfg.get('name', slug)}: {empty_count}/{total_past} past meetings "
                       f"({pct:.0f}%) have no documents (7-{RECHECK_DAYS}d window{note})")
            diagnosis["findings"].append(finding)
            print(f"  FINDING: {finding}")
        if undated:
            heal_undated_rows(slug, cfg, bodies, undated, diagnosis, dry_run)

    # ─── Finding: phase errors / empty listings in latest run ───

    for err in find_phase_errors(all_pipe_lines):
        finding = f"Latest pipeline run: {err[:160]}"
        diagnosis["findings"].append(finding)
        print(f"  FINDING: {finding}")
    for name in find_empty_listings():
        finding = f"{name}: latest scrape parsed 0 meetings (listing broken or site changed)"
        diagnosis["findings"].append(finding)
        print(f"  FINDING: {finding}")

    # ─── Finding: eScribe Cloudflare challenge ───

    until = escribe_blocked_until()
    if until:
        finding = (f"eScribe downloads paused (Cloudflare challenge) until "
                   f"{datetime.fromtimestamp(until):%H:%M}; escribe-sweep retries later")
        diagnosis["findings"].append(finding)
        print(f"  FINDING: {finding}")

    cf_fails = find_cf_bypass_failures()
    if cf_fails:
        finding = f"cf_bypass failed {len(cf_fails)}x in latest scrape/sweep runs; last: {cf_fails[-1][-140:]}"
        diagnosis["findings"].append(finding)
        print(f"  FINDING: {finding}")

    # ─── Finding: NCTD/SANDAG fetch errors ───

    agency_logs = []
    for slug, config in load_agencies().items():
        log_path = agency_data_dir(slug) / "watch.log"
        agency_logs.append((config.get("name", slug), log_path))
        permits_log = agency_data_dir(slug) / "permits" / "fetch.log"
        if permits_log.exists():
            agency_logs.append((f"{config.get('name', slug)} permits", permits_log))
    for label, log_path in agency_logs:
        log_lines_agency = read_tail(log_path, 100)
        # Scope to most recent run: find last run-start boundary
        recent_start = 0
        for i, line in enumerate(log_lines_agency):
            s = line.strip()
            if (s.startswith("Done.") or s.startswith("Fetching ") or
                    s.startswith("Resuming from") or s.startswith("Scanning ")):
                recent_start = i
        recent_agency_lines = log_lines_agency[recent_start:]
        agency_errors = [l.strip() for l in recent_agency_lines if "error" in l.lower() or "failed" in l.lower() or "Traceback" in l]
        if agency_errors:
            finding = f"{label} fetch had {len(agency_errors)} error(s) in recent log"
            diagnosis["findings"].append(finding)
            print(f"  FINDING: {finding}")
            for e in agency_errors[-3:]:
                print(f"    {e[:120]}")

    # ─── Finding: Timed-out phases ───

    if pipe_errors["timed_out_phases"]:
        for phase_line in pipe_errors["timed_out_phases"][-5:]:
            finding = f"Phase timed out: {phase_line[:120]}"
            diagnosis["findings"].append(finding)
            print(f"  FINDING: {finding}")
        diagnosis["recommendations"].append(
            "Scraper phase exceeded 30min timeout — check if site is slow or scraper is re-fetching old data"
        )

    # ─── Finding: Command not found ───

    if pipe_errors["command_not_found"]:
        finding = f"'command not found' errors ({len(pipe_errors['command_not_found'])}x) — check civic-pipeline uses python3"
        diagnosis["findings"].append(finding)
        print(f"  FINDING: {finding}")

    # ─── Finding: Overlapping runs ───

    if pipe_errors["overlapping_runs"]:
        for overlap in pipe_errors["overlapping_runs"][-3:]:
            finding = f"Overlapping run: {overlap}"
            diagnosis["findings"].append(finding)
            print(f"  FINDING: {finding}")

    # ─── Finding: Slow phases ───

    PHASE_DURATION_WARN = 1200  # 20 min
    slow_phases = [(label, dur, date) for label, dur, date in pipe_errors["phase_durations"]
                   if dur > PHASE_DURATION_WARN]
    if slow_phases:
        for label, dur, date in slow_phases[-5:]:
            finding = f"Slow phase: {label} took {dur/60:.0f}min on {date}"
            diagnosis["findings"].append(finding)
            print(f"  FINDING: {finding}")

    # ─── Finding: Extraction script crash ───
    # Scope to the most recent pipeline session (after last tally marker)
    # to avoid re-flagging old tracebacks that are still in the log window.

    recent_ext_start = 0
    for i, line in enumerate(ext_lines):
        if "=== Forward Tally" in line or "Extracting structured data:" in line:
            recent_ext_start = i

    recent_ext = ext_lines[recent_ext_start:]
    # "Error:" alone is too broad: the extractor *prints* upstream API errors it
    # handled gracefully ("API Error: Opus 5's safeguards flagged this message"),
    # and every one of those was being reported as a crash — and "crashed" is an
    # AUTOFIX_TRIGGER, so each one also spent a claude -p autofix session on a
    # run that had exited cleanly. Match Python-level failures only.
    HANDLED_ERROR_MARKERS = (
        "api error:",            # upstream CLI error the extractor classified
        "safeguards flagged",
        "error: save_failure_state",  # logged and survived
        "error: rebuild_combined",
    )
    _PY_ERROR_RE = re.compile(r"^\s*(Traceback \(most recent call last\)|[A-Za-z_][A-Za-z0-9_.]*(Error|Exception):)")

    def _is_crash_line(line):
        if any(m in line.lower() for m in HANDLED_ERROR_MARKERS):
            return False
        # cmd_extract's per-document except block logs "ERROR: extract <file>: <e>"
        # and keeps going; that is a real Python-level failure worth flagging.
        return (bool(_PY_ERROR_RE.match(line))
                or "Traceback" in line
                or line.startswith("ERROR: extract "))

    traceback_lines = [l.strip() for l in recent_ext if _is_crash_line(l.strip())]
    if traceback_lines:
        last_tb = traceback_lines[-1][:150]
        finding = f"Extraction script crashed: {last_tb}"
        diagnosis["findings"].append(finding)
        print(f"  FINDING: {finding}")

    # ─── Finding + Fix: Null-date structured records ───

    null_date_records = []
    skip_files = {"extraction-state.json", "meetings-state.json", "document-dates.json"}
    for json_file in sorted(STRUCTURED_DIR.glob("*.json")):
        if json_file.name in skip_files:
            continue
        try:
            record = json.loads(json_file.read_text())
            if not isinstance(record, dict) or "votes" not in record:
                continue
            if record.get("date") is None:
                null_date_records.append(json_file)
        except (json.JSONDecodeError, Exception):
            continue

    if null_date_records:
        finding = f"{len(null_date_records)} structured record(s) have null date"
        diagnosis["findings"].append(finding)
        print(f"  FINDING: {finding}")

        if not dry_run:
            for json_file in null_date_records:
                date_m = re.search(r'(\d{4}-\d{2}-\d{2})', json_file.name)
                if date_m:
                    record = json.loads(json_file.read_text())
                    record["date"] = date_m.group(1)
                    json_file.write_text(json.dumps(record, indent=2, default=str))
                    fix = f"Set date={date_m.group(1)} on '{json_file.name}' (inferred from filename)"
                    diagnosis["fixes_applied"].append(fix)
                    print(f"  FIX: {fix}")
                else:
                    diagnosis["recommendations"].append(
                        f"Record '{json_file.name}' has null date and no date in filename — needs manual fix"
                    )

    # ─── Finding: Low extraction throughput ───

    ext_started = ext_finished = ext_count = None
    for line in ext_lines:
        line = line.strip()
        m = re.match(r'Extracting structured data: (\d+) sources', line)
        if m:
            ext_count = int(m.group(1))
        ts_m = re.match(r'\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]', line)
        if ts_m:
            try:
                ts = datetime.strptime(ts_m.group(1), '%Y-%m-%d %H:%M:%S')
                if ext_started is None:
                    ext_started = ts
                ext_finished = ts
            except ValueError:
                pass
    done_m = re.search(r'(\d+) extracted', "\n".join(l.strip() for l in ext_lines[-5:]))
    actual_extracted = int(done_m.group(1)) if done_m else 0

    if ext_started and ext_finished and ext_count and ext_count > 10:
        duration_min = (ext_finished - ext_started).total_seconds() / 60
        if duration_min > 30 and actual_extracted < max(3, ext_count * 0.05):
            finding = (
                f"Low extraction throughput: {actual_extracted}/{ext_count} docs in {duration_min:.0f}min — "
                f"expected ~1 doc/3min. Check extraction log for repeated failures or session limit loops."
            )
            diagnosis["findings"].append(finding)
            print(f"  FINDING: {finding}")

    # ─── Finding: Stalled pipeline ───

    # Zero extractions with an empty queue is idle, not stalled. Only an
    # unbroken streak counts: a productive run resets it.
    if pipe_errors["zero_extraction_runs"] >= 3 and len(remaining) > 0:
        since = pipe_errors["last_productive_run"] or "unknown"
        finding = (f"Pipeline produced zero extractions "
                   f"{pipe_errors['zero_extraction_runs']} runs in a row "
                   f"(last productive run {since}) with {len(remaining)} file(s) queued")
        diagnosis["findings"].append(finding)
        print(f"  FINDING: {finding}")

        if blockers and auth_status != "broken":
            diagnosis["recommendations"].append(
                "Blocking files have been skipped — next run should resume progress"
            )
        elif auth_status == "broken":
            diagnosis["recommendations"].append(
                "Auth is broken — fix auth first, then pipeline will self-recover"
            )
        else:
            diagnosis["recommendations"].append(
                "No obvious blocker found — check structured-extraction.log manually"
            )

    # ─── Finding: Terminated pipeline ───

    if pipe_errors["terminated_phases"]:
        finding = f"Pipeline was terminated/killed on: {', '.join(pipe_errors['terminated_phases'])}"
        diagnosis["findings"].append(finding)
        print(f"  FINDING: {finding}")

    # ─── Retry failed phases ───

    RETRYABLE_PHASES = {
        "meeting merge": ("python3", "transforms/meeting_merge.py"),
        "monthly rollup": ("python3", "transforms/monthly_rollup.py"),
    }

    if not dry_run and pipe_errors["failed_phases"]:
        print()
        for failed_line in pipe_errors["failed_phases"]:
            for phase_name, cmd in RETRYABLE_PHASES.items():
                if phase_name.replace(" ", "").lower() in failed_line.replace(" ", "").lower():
                    print(f"  RETRY: {phase_name} (failed earlier this run)...")
                    try:
                        result = subprocess.run(
                            list(cmd),
                            capture_output=True, text=True, timeout=300,
                            cwd=str(REPO_ROOT),
                        )
                        if result.returncode == 0:
                            fix = f"Retried {phase_name} — succeeded"
                            diagnosis["fixes_applied"].append(fix)
                            print(f"  FIX: {fix}")
                        else:
                            err_tail = (result.stderr or result.stdout or "")[-200:]
                            finding = f"Retry of {phase_name} failed again: {err_tail}"
                            diagnosis["findings"].append(finding)
                            print(f"  RETRY FAILED: {phase_name} — {err_tail}")
                    except subprocess.TimeoutExpired:
                        diagnosis["findings"].append(f"Retry of {phase_name} timed out (5min)")
                        print(f"  RETRY TIMEOUT: {phase_name}")
                    break

    # ─── Auto-fix via claude -p ───

    AUTOFIX_TRIGGERS = [
        "crashed", "CLI not found", "command not found",
        "ModuleNotFoundError", "ImportError", "TypeError",
        "RETRY FAILED",
        "Low extraction throughput",
        "JSON parse errors",
        "wasted cold extraction window",
    ]
    AUTOFIX_SKIP = ["authentication is broken", "rate-limited"]

    unresolved = [f for f in diagnosis["findings"] if f not in [fix.split(" — ")[0] for fix in diagnosis["fixes_applied"]]]
    autofix_eligible = (
        unresolved
        and any(trigger in f for f in unresolved for trigger in AUTOFIX_TRIGGERS)
        and not any(skip in f for f in unresolved for skip in AUTOFIX_SKIP)
    )

    if dry_run and autofix_eligible:
        autofix_prompt = build_autofix_prompt(unresolved, ext_lines, pipe_lines)
        print(f"\n  AUTOFIX (dry-run): Would run claude -p with {len(unresolved)} finding(s)")
        print(f"  Prompt ({len(autofix_prompt)} chars):")
        for line in autofix_prompt.split("\n")[:15]:
            print(f"    {line}")
        print("    ...")

    should_autofix = autofix_eligible and not dry_run

    # Cooldown: don't retry if last run also auto-fixed the same findings
    if should_autofix and DIAGNOSIS_LOG.exists():
        try:
            last_diag = None
            with open(DIAGNOSIS_LOG) as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            last_diag = json.loads(line)
                        except json.JSONDecodeError:
                            pass
            if last_diag and last_diag.get("autofix_ran"):
                last_unresolved = set(last_diag.get("autofix_findings", []))
                current_unresolved = set(unresolved)
                if current_unresolved & last_unresolved:
                    print("\n  AUTOFIX COOLDOWN: Same findings persisted after last auto-fix. Skipping.")
                    diagnosis["recommendations"].append(
                        "Auto-fix already attempted for these findings — needs manual investigation"
                    )
                    should_autofix = False
        except Exception:
            pass

    if should_autofix:
        autofix_prompt = build_autofix_prompt(unresolved, ext_lines, pipe_lines)
        print(f"\n  AUTOFIX: Running claude -p to diagnose and fix ({len(unresolved)} unresolved finding(s))...")

        autofix_log = DATA_DIR / "doctor-autofix.log"
        start_time = time.time()
        try:
            result = subprocess.run(
                ["claude", "-p"],
                input=autofix_prompt,
                capture_output=True, text=True,
                timeout=900,
                cwd=str(REPO_ROOT),
            )
            elapsed = time.time() - start_time
            response = result.stdout or result.stderr or "(no output)"

            with open(autofix_log, "a") as f:
                f.write(f"\n{'='*60}\n")
                f.write(f"[{now.isoformat()}] Auto-fix attempt ({elapsed:.0f}s)\n")
                f.write(f"Findings: {json.dumps(unresolved)}\n")
                f.write(f"Exit code: {result.returncode}\n")
                f.write(f"Response:\n{response}\n")

            if result.returncode == 0:
                fix = f"Auto-fix ran successfully ({elapsed:.0f}s)"
                diagnosis["fixes_applied"].append(fix)
                print(f"  AUTOFIX DONE: {fix}")
            else:
                print(f"  AUTOFIX FAILED (exit {result.returncode}, {elapsed:.0f}s)")
                diagnosis["findings"].append(f"Auto-fix failed (exit {result.returncode})")

            diagnosis["autofix_ran"] = True
            diagnosis["autofix_findings"] = unresolved
            diagnosis["autofix_duration_s"] = round(elapsed)

        except subprocess.TimeoutExpired:
            elapsed = time.time() - start_time
            print(f"  AUTOFIX TIMEOUT ({elapsed:.0f}s)")
            diagnosis["findings"].append("Auto-fix timed out (15min)")
            diagnosis["autofix_ran"] = True
            diagnosis["autofix_findings"] = unresolved
            diagnosis["autofix_duration_s"] = round(elapsed)
        except FileNotFoundError:
            print("  AUTOFIX SKIPPED: claude CLI not in PATH")
            diagnosis["recommendations"].append("claude CLI not available for auto-fix")

    # ─── Self-evaluation: check if previous fixes worked ───

    if DIAGNOSIS_LOG.exists():
        prev_diagnoses = []
        with open(DIAGNOSIS_LOG) as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        prev_diagnoses.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue

        if prev_diagnoses:
            last = prev_diagnoses[-1]
            last_fixes = last.get("fixes_applied", [])
            last_remaining = last.get("stats", {}).get("remaining_files", 0)
            current_remaining = len(remaining)

            if last_fixes:
                delta = last_remaining - current_remaining
                if delta > 0:
                    eval_msg = f"Previous fixes worked: {delta} files processed since last diagnosis"
                    diagnosis["self_eval"] = eval_msg
                    print(f"\n  SELF-EVAL: {eval_msg}")
                elif delta == 0 and last_remaining > 0:
                    eval_msg = "Previous fixes had no effect — still stuck at same count"
                    diagnosis["self_eval"] = eval_msg
                    print(f"\n  SELF-EVAL: {eval_msg}")

                    # Escalate: if we applied fixes and nothing changed, flag for manual review
                    diagnosis["recommendations"].append(
                        "Previous automatic fixes did not help — needs manual investigation"
                    )

    # ─── Summary ───

    print()
    if not diagnosis["findings"]:
        print("  No issues found. Pipeline is healthy.")
        diagnosis["status"] = "healthy"
    elif not diagnosis["fixes_applied"] and not diagnosis["recommendations"]:
        diagnosis["status"] = "issues_found"
    elif diagnosis["fixes_applied"]:
        diagnosis["status"] = "fixes_applied"
        print(f"\n  Applied {len(diagnosis['fixes_applied'])} fix(es).")
    else:
        diagnosis["status"] = "needs_attention"

    if diagnosis["recommendations"]:
        print("\n  Recommendations:")
        for r in diagnosis["recommendations"]:
            print(f"    → {r}")

    # ─── Persist ───

    if dry_run:
        print("\n  Dry run: diagnosis not saved.")
    else:
        with open(DIAGNOSIS_LOG, "a") as f:
            f.write(json.dumps(diagnosis, default=str) + "\n")
        print(f"\n  Diagnosis saved to {DIAGNOSIS_LOG}")

    # ─── Deliver ───
    # Last, and after the persist, so a diagnosis is recorded even if delivery fails.
    deliver_alert(diagnosis, dry_run=dry_run)
    return diagnosis


ALERT_NAME = "civic-pipeline"
# Cron runs with PATH=/usr/bin:/bin, so ~/.local/bin is not on it and a bare name would
# silently not be found. Look for the symlink and the real file by absolute path.
_JOB_ALERT_PATHS = (
    Path.home() / ".local/bin/job-alert",
    Path.home() / "vault/claude-brain/tools/job-alert",
)


def _job_alert() -> str | None:
    from shutil import which

    found = which("job-alert")
    if found:
        return found
    for candidate in _JOB_ALERT_PATHS:
        if candidate.is_file():
            return str(candidate)
    return None


def deliver_alert(diagnosis, dry_run=False):
    """Put the findings worth a person's attention where a person will see them.

    Until this existed the doctor's whole output went to `pipeline-doctor.jsonl` and
    `pipeline-cron.log`, and nothing read either. On 2026-11-22 it correctly diagnosed a
    stale North County Transit District scraper and the only reason anybody knew is that
    the file was opened by hand. A diagnosis nobody reads is a diagnosis that did not
    happen.

    `job-alert` writes `~/.claude/state/civic-pipeline-alert.md`, which `claude-state-hook`
    injects at the start of every Claude Code session on this machine. So the alert is not
    delivered and does not push; it waits in the one place that is opened many times a day.

    Only `alert_triage.ALERTABLE` findings raise. Alerting on "the doctor found something"
    would fire on 96% of the 260 recorded runs, which is how an alert gets ignored. A clean
    run clears the file, so its presence always means the current state and never a stale
    event.

    Never raises. Failing to deliver an alert must not fail the diagnosis that produced it.
    """
    if dry_run:
        print("  Dry run: alert not raised or cleared.")
        return None
    if alert_triage is None:
        print("  WARN: scripts/alert_triage.py not importable; no alert delivered")
        return None

    tool = _job_alert()
    if not tool:
        print("  WARN: job-alert not found; findings stay in pipeline-doctor.jsonl only")
        return None

    try:
        urgent = alert_triage.alertable(diagnosis)
    except Exception as exc:  # a triage bug must not cost the diagnosis
        print(f"  WARN: triage failed ({exc}); no alert delivered")
        return None

    try:
        if not urgent:
            subprocess.run([tool, "ok", ALERT_NAME], capture_output=True, text=True,
                           timeout=30)
            return False

        lines = []
        for item in urgent:
            lines.append(f"- {item}")
            lines.append(f"  _{alert_triage.why(item)}_")
        lines.append("")
        lines.append(
            f"Full diagnosis: `{DIAGNOSIS_LOG}` (last line). Run log: `{PIPELINE_LOG}`."
        )
        lines.append(
            "Re-diagnose without changing anything: "
            "`cd ~/repos/yimby.watchdog && python3 pipeline_doctor.py --dry-run`."
        )
        title = (
            f"civic-pipeline: {len(urgent)} finding(s) that mean content is being missed"
            if len(urgent) > 1
            else "civic-pipeline: content is being missed"
        )
        subprocess.run([tool, "fail", ALERT_NAME, "--title", title, "--body", "-"],
                       input="\n".join(lines), capture_output=True, text=True, timeout=30)
        print(f"  ALERT raised: {len(urgent)} finding(s) via job-alert {ALERT_NAME}")
        return True
    except Exception as exc:
        print(f"  WARN: could not deliver alert ({exc})")
        return None


def show_history():
    """Show diagnosis history."""
    if not DIAGNOSIS_LOG.exists():
        print("No diagnosis history found.")
        return

    with open(DIAGNOSIS_LOG) as f:
        entries = [json.loads(l) for l in f if l.strip()]

    if not entries:
        print("No diagnosis history found.")
        return

    print(f"Pipeline Doctor — {len(entries)} diagnoses\n")
    for e in entries[-10:]:
        ts = e.get("timestamp", "?")[:16]
        status = e.get("status", "?")
        remaining = e.get("stats", {}).get("remaining_files", "?")
        fixes = len(e.get("fixes_applied", []))
        findings = len(e.get("findings", []))
        self_eval = e.get("self_eval", "")

        icon = {"healthy": "OK", "fixes_applied": "FIX", "needs_attention": "WARN",
                "issues_found": "INFO"}.get(status, "?")

        print(f"  [{icon}] {ts}  remaining={remaining}  findings={findings}  fixes={fixes}")
        if self_eval:
            print(f"         eval: {self_eval}")
        for f in e.get("fixes_applied", []):
            print(f"         fix: {f}")
        for r in e.get("recommendations", []):
            print(f"         rec: {r}")
        print()


def main():
    parser = argparse.ArgumentParser(description="Pipeline diagnostics and self-healing")
    parser.add_argument("--dry-run", action="store_true", help="Diagnose only, don't apply fixes")
    parser.add_argument("--history", action="store_true", help="Show diagnosis history")
    args = parser.parse_args()

    if args.history:
        show_history()
    else:
        diagnose(dry_run=args.dry_run)


if __name__ == "__main__":
    main()
