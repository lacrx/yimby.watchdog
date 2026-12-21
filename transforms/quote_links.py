"""Link each transcript quote to the second of the video where it was said.

Why (2026-12-21): a caption quote can be misheard. Every caption line has a
start time, so a reader can check a quote in ten seconds if it links to that
second of the video. This module finds the quote in the timed segments
(data/transcripts/<id>-transcript.json) and builds the host's own seek link.
It reads files on disk only; no network, no model.

Seek links, as each host's player takes them (checked 2026-12-21):
  - YouTube:  https://www.youtube.com/watch?v=<id>&t=<s>s
  - Granicus: https://<host>/player/clip/<clip>?entrytime=<s>
  - Swagit:   https://<host>/videos/<id>?ts=<s>  (the page's own share link)
"""

import json
import re
from functools import lru_cache
from pathlib import Path

from transforms.fact_check import norm, quote_body

RUN = 6  # words of the quote that must appear together in the captions
LEAD = 3  # seconds before the line starts, so the sentence is heard whole

YOUTUBE_RE = re.compile(r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|live/|embed/)|youtu\.be/)([\w-]{11})")
GRANICUS_RE = re.compile(r"^(https?://[\w.-]+\.granicus\.com)/(?:videos/(\d+)/captions\.vtt|player/clip/(\d+))")
SWAGIT_RE = re.compile(r"^(https?://[\w.-]+\.swagit\.com/videos/\d+)")


def seek_url(video_url, seconds):
    """The host's link to `seconds` into the video, or None for an unknown host."""
    s = max(0, int(seconds))
    u = str(video_url or "")
    m = YOUTUBE_RE.search(u)
    if m:
        return f"https://www.youtube.com/watch?v={m.group(1)}&t={s}s"
    m = GRANICUS_RE.match(u)
    if m:
        return f"{m.group(1)}/player/clip/{m.group(2) or m.group(3)}?entrytime={s}"
    m = SWAGIT_RE.match(u)
    if m:
        return f"{m.group(1)}?ts={s}"
    return None


def find_second(quote, segments):
    """Start time of the caption segment where the quote begins, or None.

    The first RUN-word run of the quote found in the captions marks the spot,
    moved back by the run's offset in the quote. Runs are tried in order, so a
    misheard opening word still finds the sentence.
    """
    words = norm(quote_body(quote)).split()
    if len(words) < RUN:
        return None
    tokens, owner = [], []
    for i, seg in enumerate(segments):
        for w in norm(seg.get("text", "")).split():
            tokens.append(w)
            owner.append(i)
    text = " " + " ".join(tokens) + " "
    for k in range(len(words) - RUN + 1):
        run = " " + " ".join(words[k:k + RUN]) + " "
        at = text.find(run)
        if at < 0:
            continue
        pos = max(0, text.count(" ", 0, at + 1) - 1 - k)
        return float(segments[owner[pos]].get("start") or 0)
    return None


@lru_cache(maxsize=4)
def _video_urls(data_dir):
    """{meeting_id: video url} from fetch_captions' state and the Whisper batch."""
    d = Path(data_dir)
    out = {}
    try:
        for row in json.loads((d / "transcribe-batch.json").read_text()):
            if isinstance(row, dict) and row.get("meeting_id") and row.get("url"):
                out[str(row["meeting_id"])] = row["url"]
    except (OSError, ValueError, TypeError):
        pass
    try:
        for mid, v in json.loads((d / "captions-state.json").read_text()).items():
            if isinstance(v, dict) and v.get("status") == "ok" and v.get("url"):
                out[mid] = v["url"]
    except (OSError, ValueError, AttributeError):
        pass
    return out


def links(record, data_dir):
    """[{quote, seconds, url}] for a transcript record's key quotes that are found."""
    name = str(record.get("_source") or "")
    if record.get("_source_type") != "transcript" or not name.endswith("-transcript.txt"):
        return []
    mid = name[:-len("-transcript.txt")]
    video = _video_urls(str(data_dir)).get(mid)
    if not video or not seek_url(video, 0):
        return []
    try:
        segments = json.loads((Path(data_dir) / "transcripts" / f"{mid}-transcript.json").read_text())
    except (OSError, ValueError):
        return []
    if not isinstance(segments, list):
        return []
    out = []
    for q in record.get("key_quotes") or []:
        sec = find_second(q, segments)
        if sec is not None:
            at = max(0, int(sec) - LEAD)
            out.append({"quote": q, "seconds": at, "url": seek_url(video, at)})
    return out
