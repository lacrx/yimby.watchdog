#!/usr/bin/env python3
"""Fetch the captions a meeting's video host already publishes, before anything pays for Whisper.

Why (2026-12-19): three of our video hosts serve timed captions for free, and the
pipeline used none of them. Every transcript in data/transcripts/ came from a manual
Whisper run, and the nightly cron never transcribes. A sample check found captions on:

- Granicus (`<base>/videos/<clip_id>/captions.vtt`): San Diego's council, nearly all of
  it; Encinitas from 2026; San Marcos effectively never. No captions is an 8-byte
  "WEBVTT" file, not a 404.
- Swagit (Carlsbad): the video page's <track> points at a .vtt, on about a third of
  videos since late 2022.
- YouTube (Oceanside, SANDAG, NCTD): automatic captions, unpunctuated and weak on names.

Output is the Whisper shape, so everything downstream reads it unchanged:
`data/transcripts/<meeting_id>-transcript.json` (a list of {start, end, text}) and
`-transcript.txt` (the texts joined by newlines). A meeting that already has a
transcript is never touched, so Whisper output wins where both exist.

`data/captions-state.json` remembers each meeting's result. A meeting with no captions
is checked again once a day for RECHECK_DAYS after the meeting (hosts caption late),
then left alone. An error is retried next run, up to MAX_ERRORS runs in a row.

Some Granicus files are encoder noise, not speech: San Marcos 2008-09 and some cues of
Encinitas and San Diego clips are runs like "&o&o&o" or DEL characters. clean() drops
those cues, and a file with fewer than MIN_WORDS words left counts as no captions.
`--audit` applies the same test to caption transcripts already on disk.

Usage:
    python transforms/fetch_captions.py                 # all enabled agencies
    python transforms/fetch_captions.py --agency carlsbad --limit 20
    python transforms/fetch_captions.py --dry-run       # list what would be fetched
    python transforms/fetch_captions.py --max-seconds 1500
    python transforms/fetch_captions.py --audit [--dry-run]  # re-check saved captions
"""

import argparse
import html
import json
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
from civic_utils import DATA_DIR, agency_meetings_dir, load_agencies, unwatched  # noqa: E402
from lib import http  # noqa: E402

TRANSCRIPTS_DIR = DATA_DIR / "transcripts"
STATE_FILE = DATA_DIR / "captions-state.json"
BATCH_FILE = DATA_DIR / "transcribe-batch.json"

RECHECK_DAYS = 30
MAX_ERRORS = 5  # a meeting that errors this many runs in a row is left alone
PACE = {"granicus": 0.5, "swagit": 0.5, "youtube": 2.0}
# YouTube answers a burst with "confirm you're not a bot"; stop asking for the run.
YOUTUBE_FAILURE_LIMIT = 5

YOUTUBE_RE = re.compile(
    r"^https?://(?:(?:www\.|m\.)?youtube\.com/(?:watch\?(?:[^#]*&)?v=|live/)([\w-]{11})"
    r"|youtu\.be/([\w-]{11}))", re.IGNORECASE)
SWAGIT_RE = re.compile(r"^https?://[\w.-]+\.swagit\.com/videos/\d+", re.IGNORECASE)
TRACK_RE = re.compile(r"<track\b[^>]*\bsrc=[\"']([^\"']+\.vtt[^\"']*)[\"']", re.IGNORECASE)
TIME_RE = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{3})")
TAG_RE = re.compile(r"<[^>]+>")
NOISE_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]|([^\s\d.]{1,4})\1{7,}")  # digits: 100000
WORD_RE = re.compile(r"[A-Za-z']*[AEIOUYaeiouy][A-Za-z']*")
MIN_WORDS = 20  # opening and adjourning to closed session is about 45


class NoCaptions(Exception):
    """The host answered and has no captions for this video."""


# ── Parsing ──

def _seconds(stamp):
    m = TIME_RE.fullmatch(stamp.strip())
    if not m:
        raise ValueError(f"bad timestamp {stamp!r}")
    h, mi, s, ms = m.groups()
    return int(h or 0) * 3600 + int(mi) * 60 + int(s) + int(ms) / 1000


def parse_vtt(text):
    """WebVTT to [{start, end, text}]. Drops cue ids, NOTE/STYLE blocks, tags, and a cue
    that only repeats the one before it (rolling captions)."""
    segments = []
    for block in re.split(r"\r?\n\s*\r?\n", text.replace("\ufeff", "")):
        lines = [l for l in block.strip().splitlines() if l.strip()]
        arrow = next((i for i, l in enumerate(lines) if "-->" in l), None)
        if arrow is None:
            continue
        start, _, rest = lines[arrow].partition("-->")
        try:
            begin, end = _seconds(start), _seconds(rest.split()[0])
        except (ValueError, IndexError):
            continue
        cue = " ".join(html.unescape(TAG_RE.sub("", l)).strip() for l in lines[arrow + 1:])
        cue = re.sub(r"\s+", " ", cue).strip()
        if not cue or (segments and segments[-1]["text"] == cue):
            continue
        segments.append({"start": round(begin, 3), "end": round(end, 3), "text": cue})
    return segments


def parse_json3(data):
    """YouTube's json3 caption format to [{start, end, text}]."""
    segments = []
    for ev in data.get("events", []):
        segs = ev.get("segs")
        if not segs or ev.get("aAppend"):
            continue
        cue = re.sub(r"\s+", " ", "".join(s.get("utf8", "") for s in segs)).strip()
        if not cue:
            continue
        start = ev.get("tStartMs", 0) / 1000
        segments.append({"start": round(start, 3),
                         "end": round(start + ev.get("dDurationMs", 0) / 1000, 3),
                         "text": cue})
    return segments


def pick_youtube_track(info):
    """The json3 URL of the best English track in yt-dlp's -J output: a human-made
    subtitle first, then the automatic caption in the spoken language, then any
    automatic English. None if the video has none."""
    def json3(tracks):
        return next((t["url"] for t in tracks or [] if t.get("ext") == "json3" and t.get("url")), None)

    subs = info.get("subtitles") or {}
    for lang in sorted(subs, key=lambda l: (l != "en", l)):
        if lang == "en" or lang.startswith("en-"):
            url = json3(subs[lang])
            if url:
                return url
    auto = info.get("automatic_captions") or {}
    for lang in ("en-orig", "en", "en-US"):
        url = json3(auto.get(lang))
        if url:
            return url
    return None


# ── Finding each meeting's caption source ──

def _meeting_date(m):
    raw = str(m.get("date") or "").split("T")[0]
    for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            pass
    return None


def caption_source(m, agency_cfg, batch_urls):
    """(kind, locator) for one meeting.json, or None when its host has no caption route."""
    # no_assets is not a reason to skip: on Granicus it marks a video-only clip.
    if m.get("cancelled") or m.get("superseded_by"):
        return None
    if agency_cfg.get("platform") == "granicus":
        # Only clip-<n> rows have a video; evt-<n> rows are agendas not yet recorded.
        mid = str(m.get("id") or "")
        clip = mid[5:] if mid.startswith("clip-") and mid[5:].isdigit() else None
        if clip and agency_cfg.get("base_url"):
            return "granicus", f"{agency_cfg['base_url'].rstrip('/')}/videos/{clip}/captions.vtt"
    url = str(m.get("video_url") or batch_urls.get(str(m.get("id"))) or "").strip()
    if SWAGIT_RE.match(url):
        return "swagit", url
    if YOUTUBE_RE.match(url):
        return "youtube", url
    return None


def load_batch_urls():
    """meeting_id -> video URL from discover_videos' batch file (how Oceanside's YouTube
    playlist videos are tied to meetings)."""
    try:
        return {str(e["meeting_id"]): e["url"] for e in json.loads(BATCH_FILE.read_text())
                if e.get("meeting_id") and e.get("url")}
    except (OSError, json.JSONDecodeError, TypeError, KeyError):
        return {}


def has_transcript(mid):
    txt = TRANSCRIPTS_DIR / f"{mid}-transcript.txt"
    return txt.exists() and txt.stat().st_size > 0


def due(entry, meeting_day, today):
    """Whether a meeting with this state entry should be checked now."""
    if not entry:
        return True
    if entry.get("status") == "error":
        return entry.get("errors", 1) < MAX_ERRORS
    if entry.get("status") != "none":
        return False
    if meeting_day is None or (today - meeting_day).days > RECHECK_DAYS:
        return False
    return entry.get("checked", "") < today.isoformat()


# ── Fetching ──

def fetch_granicus(url, session):
    r = session.get(url)
    if r.status_code == 404:
        raise NoCaptions("404")
    r.raise_for_status()
    return parse_vtt(r.text)


def fetch_swagit(url, session):
    page = session.get(url)
    page.raise_for_status()
    track = TRACK_RE.search(page.text)
    if not track:
        raise NoCaptions("no caption track on the video page")
    vtt_url = html.unescape(track.group(1))
    if vtt_url.startswith("/"):
        vtt_url = re.match(r"^https?://[^/]+", url).group(0) + vtt_url
    r = session.get(vtt_url)
    if r.status_code == 404:
        raise NoCaptions("caption track 404")
    # Some pages link a .vtt the S3 bucket does not hold. S3 answers a missing key with
    # 403 AccessDenied when listing is off, while a real file there answers 200 (Carlsbad,
    # 2026-12-20). Any other 403 is still an error.
    if r.status_code == 403 and "<Code>AccessDenied</Code>" in r.text[:500]:
        raise NoCaptions("caption track missing from storage (403 AccessDenied)")
    r.raise_for_status()
    return parse_vtt(r.text)


def js_runtime():
    """yt-dlp's --js-runtimes value for a node on this machine, or None.

    Cron's PATH has no node (nvm puts it under ~/.nvm), so look there too.
    """
    found = shutil.which("node") or shutil.which("deno")
    if not found:
        nvm = sorted(Path.home().glob(".nvm/versions/node/*/bin/node"))
        found = str(nvm[-1]) if nvm else None
    if not found:
        return None
    return f"{Path(found).name}:{found}"


def fetch_youtube(url, session):
    # Without a JS runtime YouTube answers "This video is not available" for some
    # channels (San Diego's hearings, 2026-12-21); with one, the default clients
    # list captions but no format, which --ignore-no-formats-error lets through.
    js = js_runtime()
    extra = ["--js-runtimes", js, "--ignore-no-formats-error"] if js else []
    try:
        out = subprocess.run(
            [sys.executable, "-m", "yt_dlp", "-J", "--skip-download", "--no-warnings", *extra, url],
            capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        raise RuntimeError("yt-dlp timed out")
    if out.returncode != 0:
        err = out.stderr.strip().splitlines()[-1:] or ["yt-dlp failed"]
        if re.search(r"unavailable|not available|private video|removed|does not exist", err[0], re.I):
            raise NoCaptions(err[0][:200])
        raise RuntimeError(err[0][:300])
    track = pick_youtube_track(json.loads(out.stdout))
    if not track:
        raise NoCaptions("no English captions")
    r = session.get(track)
    r.raise_for_status()
    return parse_json3(r.json())


FETCHERS = {"granicus": fetch_granicus, "swagit": fetch_swagit, "youtube": fetch_youtube}


def clean(segments):
    """Drop encoder-noise cues; [] when what is left is too little to be speech."""
    kept = [s for s in segments if not NOISE_RE.search(s["text"])]
    words = sum(len(WORD_RE.findall(s["text"])) for s in kept)
    return kept if words >= MIN_WORDS else []


def audit(state, dry_run=False):
    """Re-clean caption transcripts on disk. Noise-only ones are removed, with any
    extraction made from them, and marked none; mixed ones are rewritten."""
    removed = rewritten = 0
    for mid, entry in sorted(state.items()):
        path = TRANSCRIPTS_DIR / f"{mid}-transcript.json"
        if entry.get("status") != "ok" or not path.exists():
            continue
        segments = json.loads(path.read_text())
        kept = clean(segments)
        if len(kept) == len(segments):
            continue
        if kept:
            rewritten += 1
            print(f"  {mid}: dropped {len(segments) - len(kept)} of {len(segments)} noise cues")
        else:
            removed += 1
            print(f"  {mid}: noise only, removed")
        if dry_run:
            continue
        stale = DATA_DIR / "structured" / f"{mid}-transcript.json"
        stale.unlink(missing_ok=True)  # extracted from noise; rebuilt from the clean text
        if kept:
            entry["chars"] = save_transcript(mid, kept)
            entry["segments"] = len(kept)
        else:
            (TRANSCRIPTS_DIR / f"{mid}-transcript.txt").unlink(missing_ok=True)
            path.unlink()
            entry.update(status="none", reason="caption noise")
            entry.pop("chars", None)
            entry.pop("segments", None)
    if not dry_run:
        save_state(state)
    print(f"Audit: {removed} removed, {rewritten} rewritten.")
    return 0


def save_transcript(mid, segments):
    TRANSCRIPTS_DIR.mkdir(parents=True, exist_ok=True)
    (TRANSCRIPTS_DIR / f"{mid}-transcript.json").write_text(json.dumps(segments, indent=2))
    text = "\n".join(s["text"] for s in segments)
    tmp = TRANSCRIPTS_DIR / f".{mid}-transcript.txt.tmp"
    tmp.write_text(text)
    tmp.replace(TRANSCRIPTS_DIR / f"{mid}-transcript.txt")  # .txt last: it marks "done"
    return len(text)


def load_state():
    try:
        return json.loads(STATE_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(state):
    tmp = STATE_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True))
    tmp.replace(STATE_FILE)


def candidates(agency_filter=None):
    """(agency, meeting_id, meeting_day, kind, locator), newest meeting first."""
    batch_urls = load_batch_urls()
    found = []
    for slug, cfg in load_agencies(enabled_only=True).items():
        if agency_filter and slug != agency_filter:
            continue
        mdir = agency_meetings_dir(slug)
        if not mdir.exists():
            continue
        for mf in mdir.glob("*/meeting.json"):
            try:
                m = json.loads(mf.read_text())
            except (OSError, json.JSONDecodeError):
                continue
            m.setdefault("id", mf.parent.name)
            if unwatched(slug, m.get("body")):
                continue
            src = caption_source(m, cfg, batch_urls)
            if src:
                found.append((slug, mf.parent.name, _meeting_date(m), *src))
    found.sort(key=lambda c: c[2] or datetime.min.date(), reverse=True)
    return found


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--agency", help="one agency slug")
    ap.add_argument("--limit", type=int, default=0, help="stop after this many fetch attempts")
    ap.add_argument("--max-seconds", type=int, default=0, help="stop starting fetches after this long")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--audit", action="store_true", help="re-check saved caption transcripts")
    args = ap.parse_args(argv)

    today = datetime.now().date()
    state = load_state()
    if args.audit:
        return audit(state, args.dry_run)
    todo = [c for c in candidates(args.agency)
            if not has_transcript(c[1]) and due(state.get(c[1]), c[2], today)]
    if args.limit:
        todo = todo[:args.limit]
    by_kind = {}
    for c in todo:
        by_kind[c[3]] = by_kind.get(c[3], 0) + 1
    print(f"Captions: {len(todo)} meetings to check {by_kind}")
    if args.dry_run:
        for slug, mid, day, kind, loc in todo[:40]:
            print(f"  {slug:12s} {mid:40s} {day} {kind:8s} {loc}")
        return 0

    session = http.Session()
    started = time.monotonic()
    got = none = errors = 0
    youtube_failures = 0
    for i, (slug, mid, day, kind, loc) in enumerate(todo, 1):
        if args.max_seconds and time.monotonic() - started > args.max_seconds:
            print(f"  Out of time after {i - 1} meetings; the rest wait for the next run.")
            break
        if kind == "youtube" and youtube_failures >= YOUTUBE_FAILURE_LIMIT:
            continue
        entry = {"checked": today.isoformat(), "kind": kind, "url": loc}
        previous = state.get(mid) or {}
        try:
            raw = FETCHERS[kind](loc, session)
            if not raw:
                raise NoCaptions("empty caption file")
            segments = clean(raw)
            if not segments:
                raise NoCaptions("caption noise")
            chars = save_transcript(mid, segments)
            entry.update(status="ok", segments=len(segments), chars=chars)
            got += 1
            print(f"  [{i}/{len(todo)}] {slug} {mid}: {len(segments)} cues, {chars:,} chars ({kind})")
        except NoCaptions as e:
            entry.update(status="none", reason=str(e)[:200])
            none += 1
        except Exception as e:  # one meeting's failure must not stop the rest
            entry.update(status="error", reason=f"{type(e).__name__}: {e}"[:300],
                         errors=previous.get("errors", 0) + 1 if previous.get("status") == "error" else 1)
            errors += 1
            if kind == "youtube":
                youtube_failures += 1
                if youtube_failures == YOUTUBE_FAILURE_LIMIT:
                    print(f"  YouTube failed {YOUTUBE_FAILURE_LIMIT} times; skipping it for this run.")
            print(f"  [{i}/{len(todo)}] {slug} {mid}: ERROR {entry['reason']}")
        else:
            if kind == "youtube":
                youtube_failures = 0
        state[mid] = entry
        if i % 25 == 0:
            save_state(state)
        time.sleep(PACE.get(kind, 0.5))
    save_state(state)

    print(f"Done: {got} captioned, {none} without captions, {errors} errors.")
    if errors and not got and not none:
        print("ERROR: every caption fetch failed")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
