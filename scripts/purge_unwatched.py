"""
Delete the stored documents of unwatched bodies (skip_extract_bodies), locally and on S3.

The meeting listing stays: meeting.json and state.json rows are kept, so the
source is still known and still refreshed each night. The doc index is rebuilt
from the files left. Gone are the PDFs, text, split parts, markers, caption transcripts and
audio. Extracted records (data/structured/*.json) are kept: they hold the votes
already paid for and are small.

Usage:
    python scripts/purge_unwatched.py            # dry run: counts and bytes per agency
    python scripts/purge_unwatched.py --apply    # delete
    python scripts/purge_unwatched.py --apply --no-s3
"""

import argparse
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from civic_utils import (  # noqa: E402
    DATA_DIR, _body_from_title, _match_meeting_id, agency_docs_dir,
    agency_meetings_dir, load_agencies, load_json, rebuild_doc_index, unwatched,
)

TRANSCRIPTS_DIR = DATA_DIR / "transcripts"
AUDIO_DIR = DATA_DIR / "audio"


def unwatched_meetings(slug):
    """Meeting ids of this agency whose body is unwatched. The body comes from
    meeting.json, then the state row, then the title."""
    state = load_json(DATA_DIR / slug / "state.json") or {}
    rows = dict(state.get("meetings") or {})
    mdir = agency_meetings_dir(slug)
    if mdir.exists():
        for d in mdir.iterdir():
            meta = load_json(d / "meeting.json") if d.is_dir() else None
            if isinstance(meta, dict):
                rows[d.name] = {**(rows.get(d.name) or {}), **meta}
    out = set()
    for mid, r in rows.items():
        r = r if isinstance(r, dict) else {}
        body = r.get("body") or _body_from_title(r.get("title") or "")
        if unwatched(slug, body):
            out.add(mid)
    return out, set(rows)


def doc_owner(name, all_ids):
    """Meeting id a document file belongs to, ignoring marker suffixes."""
    base = name
    for suffix in (".skip", ".split", ".nofile", ".chunks"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
    if base.endswith(".pdf"):
        base = base[:-4] + ".txt"
    elif not base.endswith(".txt"):
        base += ".txt"
    return _match_meeting_id(base, all_ids)


def local_targets(slug, gone, all_ids):
    """Files to delete for this agency: documents, then transcripts and audio."""
    files = []
    ddir = agency_docs_dir(slug)
    if ddir.exists():
        files += [f for f in ddir.iterdir() if f.is_file() and doc_owner(f.name, all_ids) in gone]
    for mid in gone:
        files += TRANSCRIPTS_DIR.glob(f"{mid}-transcript.*")
        files += AUDIO_DIR.glob(f"{mid}.mp3")
        files += AUDIO_DIR.glob(f"{mid}_chunk*.mp3")
    return files


def s3_targets(s3, bucket, slug, gone, all_ids):
    """Keys under this agency's document prefixes, plus transcripts and audio, owned
    by an unwatched meeting. Listed from S3, so files already gone locally count."""
    keys = []
    pag = s3.get_paginator("list_objects_v2")
    for prefix in (f"archive/{slug}/documents/pdfs/", f"raw/{slug}/documents/txt/"):
        for page in pag.paginate(Bucket=bucket, Prefix=prefix):
            for o in page.get("Contents", []):
                name = o["Key"][len(prefix):]
                if "/" not in name and doc_owner(name, all_ids) in gone:
                    keys.append((o["Key"], o["Size"]))
    for mid in sorted(gone):
        for prefix in (f"raw/transcripts/{mid}-transcript.", f"archive/audio/{mid}"):
            for page in pag.paginate(Bucket=bucket, Prefix=prefix):
                for o in page.get("Contents", []):
                    rest = o["Key"][len(prefix):]
                    # archive/audio/<mid> also prefixes <mid>0.mp3; keep only this meeting's.
                    if prefix.endswith(".") or rest == ".mp3" or rest.startswith("_chunk"):
                        keys.append((o["Key"], o["Size"]))
    return keys


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--apply", action="store_true", help="delete (default is a dry run)")
    ap.add_argument("--no-s3", action="store_true", help="leave S3 alone")
    ap.add_argument("--agency", help="one agency slug")
    args = ap.parse_args(argv)

    s3 = bucket = None
    if not args.no_s3:
        bucket = os.environ.get("WATCHDOG_S3_BUCKET", "").strip()
        if bucket:
            import boto3
            s3 = boto3.client("s3")
        else:
            print("WATCHDOG_S3_BUCKET unset: local only")

    total = [0, 0, 0, 0]
    for slug, cfg in sorted(load_agencies(enabled_only=False).items()):
        if not cfg.get("skip_extract_bodies") or (args.agency and slug != args.agency):
            continue
        gone, all_ids = unwatched_meetings(slug)
        if not gone:
            continue
        files = local_targets(slug, gone, all_ids)
        size = sum(f.stat().st_size for f in files)
        keys = s3_targets(s3, bucket, slug, gone, all_ids) if s3 else []
        s3_size = sum(k[1] for k in keys)
        print(f"  {slug}: {len(gone)} meetings, {len(files)} files {size / 1e6:.0f} MB local, "
              f"{len(keys)} objects {s3_size / 1e6:.0f} MB on S3")
        if args.apply:
            for f in files:
                f.unlink(missing_ok=True)
            for i in range(0, len(keys), 1000):
                batch = [{"Key": k} for k, _ in keys[i:i + 1000]]
                resp = s3.delete_objects(Bucket=bucket, Delete={"Objects": batch, "Quiet": True})
                for err in resp.get("Errors", []):
                    print(f"    S3 delete failed: {err.get('Key')}: {err.get('Message')}")
            state = load_json(DATA_DIR / slug / "state.json") or {}
            rebuild_doc_index(slug, state, agency_docs_dir(slug))
        for i, n in enumerate((len(files), size, len(keys), s3_size)):
            total[i] += n
    verb = "Deleted" if args.apply else "Would delete"
    print(f"{verb} {total[0]} local files ({total[1] / 1e6:.0f} MB) "
          f"and {total[2]} S3 objects ({total[3] / 1e6:.0f} MB)")


if __name__ == "__main__":
    main()
