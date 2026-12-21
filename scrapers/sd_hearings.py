#!/usr/bin/env python3
"""
San Diego's land use hearings on YouTube: Planning Commission, Hearing Officer,
Historical Resources Board, and the Housing Commission board.

The city streams these on its "City of San Diego Public Hearings" channel
(UCeUQjf-auekdzU_zpcfZa4Q), one playlist per body, back to 2020. Granicus has no
Planning Commission video after 2025-07 and never had the other two. Each video
is put on a meeting row as `video_url`, and fetch_captions takes the free
automatic captions from there, as it does for Oceanside. The Housing Commission
(SDHC, a city agency with its own board) streams on its own channel; its website
is behind a Cloudflare check, so its agendas are not fetched.

Rows: Planning Commission joins sd_planning's `sdpc-<yyyymmdd>` (its agendas and
minutes); the Hearing Officer is `sdho-<yyyymmdd>` and the Historical Resources
Board `sdhrb-<yyyymmdd>` and the Housing Commission `sdhc-<yyyymmdd>`, video only
for now. The date is read from the title
("Planning Commission Meeting of November 5, 2026"); a title with no date (a
workshop) is skipped.
"""

import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
from civic_utils import agency_data_dir, load_json, save_json

PLAYLISTS = {
    # body: (meeting id prefix, playlist id[, title filter]), measured 2026-12-21
    "Planning Commission": ("sdpc", "PLWqq8RigQb-L8NcG5s5cOCNjUdKEHcRJU"),
    "Hearing Officer": ("sdho", "PLWqq8RigQb-KFktKhqfvMFedKoW55cBzd"),
    "Historical Resources Board": ("sdhrb", "PLWqq8RigQb-L0PIjDZ6gGzRBs_DdIa4Hv"),
    # The Housing Commission's own channel (UC3z-SeXHkEtjT_zw_edIO1w), "Board Meetings"
    # playlist. It also holds "TEST ..." uploads and committee meetings: keep the board.
    "Housing Commission": ("sdhc", "PLntsyPu5UAKCBwkeTxioqr-o31Uf2OxP2",
                           re.compile(r"^SDHC (Special )?Board Meeting\b", re.I)),
}
# "November 5, 2026", "February 19,2026", "Feb 27th, 2025", "November 21st  , 2024"
TITLE_DATE = re.compile(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2})"
                        r"(?:st|nd|rd|th)?\s*,?\s*(\d{4})", re.I)
# "Planning Commission 10-29-2020", "SDHC Board Meeting - 11.5.26"
NUM_DATE = re.compile(r"\b(\d{1,2})[-.](\d{1,2})[-.](\d{4}|\d{2})\b")


def title_date(title):
    """ISO date in a video title, or None."""
    t = " ".join(str(title or "").split())
    try:
        m = TITLE_DATE.search(t)
        if m:
            return datetime.strptime(f"{m.group(1)[:3]} {m.group(2)} {m.group(3)}", "%b %d %Y").date().isoformat()
        m = NUM_DATE.search(t)
        if m:
            y = int(m.group(3)) + (2000 if len(m.group(3)) == 2 else 0)
            return datetime(y, int(m.group(1)), int(m.group(2))).date().isoformat()
    except ValueError:
        pass
    return None


def list_playlist(playlist_id):
    """[(video id, title)] of a playlist, via yt-dlp's flat listing."""
    out = subprocess.run(
        [sys.executable, "-m", "yt_dlp", "--flat-playlist", "-J", "--no-warnings",
         f"https://www.youtube.com/playlist?list={playlist_id}"],
        capture_output=True, text=True, timeout=180)
    if out.returncode != 0:
        raise RuntimeError((out.stderr.strip().splitlines() or ["yt-dlp failed"])[-1][:300])
    return [(e["id"], e.get("title") or "") for e in json.loads(out.stdout).get("entries") or []
            if e.get("id")]


def attach(meetings_dir, slug, body, prefix, videos, since="", keep=None):
    """Put each dated video on its meeting row. Returns (rows created, videos attached)."""
    created = attached = 0
    seen = set()
    for vid, title in videos:
        if keep and not keep.search(title):
            continue
        iso = title_date(title)
        if not iso or iso < since:
            continue
        mid = f"{prefix}-{iso.replace('-', '')}"
        # A meeting posted in parts (HRB 2021: two or three videos, same title):
        # the first listed wins. The other parts are not transcribed yet.
        if mid in seen:
            continue
        seen.add(mid)
        y, mo, d = iso.split("-")
        us = f"{mo}/{d}/{y}"
        mf = meetings_dir / mid / "meeting.json"
        m = load_json(mf) if mf.exists() else None
        if not isinstance(m, dict):
            m = {"body": body, "title": f"{body} - {us}", "date": us, "time": "",
                 "agenda_url": None, "id": mid, "source": "youtube", "agency": slug}
            created += 1
        url = f"https://www.youtube.com/watch?v={vid}"
        if m.get("video_url") == url:
            continue
        m["video_url"] = url
        mf.parent.mkdir(parents=True, exist_ok=True)
        save_json(mf, m)
        attached += 1
    return created, attached


def fetch(slug, since=""):
    """List every playlist and attach its videos. Returns videos attached."""
    meetings_dir = agency_data_dir(slug) / "meetings"
    total = 0
    for body, (prefix, playlist, *keep) in PLAYLISTS.items():
        videos = list_playlist(playlist)
        created, attached = attach(meetings_dir, slug, body, prefix, videos, since,
                                   keep[0] if keep else None)
        total += attached
        print(f"  {body} videos: {len(videos)} listed, {attached} attached, {created} new meetings")
    return total


if __name__ == "__main__":
    fetch(sys.argv[1] if len(sys.argv) > 1 else "san_diego", sys.argv[2] if len(sys.argv) > 2 else "")
