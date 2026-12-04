#!/usr/bin/env python3
"""
OCR scanned image PDFs that pdftotext couldn't handle.

Uses ocrmypdf + tesseract to extract text from scanned documents.
Only targets docs whose .skip marker says too_short or garbled_pdf. Never replaces
an existing .txt unless the OCR text is longer. Only too_short markers are removed.

Tools are located with shutil.which. Set OCR_TOOLS_PATH (os.pathsep-separated dirs)
to prepend extra directories to PATH.

A scan OCR cannot read is re-marked ocr_failed, so the nightly pipeline run
(civic-pipeline, before extraction, with --minutes) does not retry it.

Usage:
    python scripts/ocr_scanned.py --dry-run
    python scripts/ocr_scanned.py --year 2022 2023 --agency oceanside
    python scripts/ocr_scanned.py --minutes 25
"""

import argparse
import json
import re
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from civic_utils import DATA_DIR, agency_data_dir, agency_docs_dir, load_agencies

STRUCTURED_DIR = DATA_DIR / "structured"

OCR_TOOLS_PATH = os.environ.get("OCR_TOOLS_PATH", "")
OCR_REASONS = ("too_short", "garbled_pdf")
CLEAR_REASONS = ("too_short",)   # only these markers are removed after OCR
MIN_CLEAR_CHARS = 100            # matches extract_structured.MIN_DOC_CHARS
BASE_TIMEOUT = 300
PER_PAGE_TIMEOUT = 30
MAX_TIMEOUT = 3600
# Filenames that are housing and land-use documents: OCR'd first when the
# nightly time budget cannot cover the whole queue.
PRIORITY_RE = re.compile(
    r"housing|density|adu|zon(e|ing)|eir|ceqa|general_plan|tentative|parcel|"
    r"development|subdivision|affordable|sb_?9|sb_?35|specific_plan", re.I)


def priority_first(docs):
    """Housing and land-use scans first, then newest first; stable otherwise."""
    newest = sorted(docs, key=lambda d: d["date"], reverse=True)
    return sorted(newest, key=lambda d: not PRIORITY_RE.search(d["stem"]))


def tool_env():
    path = os.environ.get("PATH", "")
    if OCR_TOOLS_PATH:
        path = f"{OCR_TOOLS_PATH}{os.pathsep}{path}"
    return {**os.environ, "PATH": path}


def check_tools(env):
    """Return a list of missing tool names (ocrmypdf is run via this interpreter)."""
    missing = [t for t in ("tesseract",) if not shutil.which(t, path=env["PATH"])]
    try:
        import ocrmypdf  # noqa: F401
    except ImportError:
        missing.append("ocrmypdf (python module)")
    return missing


def page_count(pdf_path, env):
    """Page count via pdfinfo; None if unavailable."""
    pdfinfo = shutil.which("pdfinfo", path=env["PATH"])
    if not pdfinfo:
        return None
    try:
        out = subprocess.run([pdfinfo, str(pdf_path)], capture_output=True,
                             text=True, timeout=30, env=env).stdout
    except (subprocess.TimeoutExpired, OSError):
        return None
    for line in out.splitlines():
        if line.startswith("Pages:"):
            try:
                return int(line.split()[1])
            except (IndexError, ValueError):
                return None
    return None


def ocr_timeout(pages, pdf_path):
    if pages is None:   # fall back to ~1 page per 50KB
        pages = max(1, pdf_path.stat().st_size // 50_000)
    return min(MAX_TIMEOUT, max(BASE_TIMEOUT, PER_PAGE_TIMEOUT * pages))


def skip_reason(skip_path):
    """Reason in a .skip marker, or None if absent/unreadable."""
    if not skip_path.exists():
        return None
    try:
        return json.loads(skip_path.read_text()).get("reason", "unknown")
    except (json.JSONDecodeError, OSError, AttributeError):
        return "unknown"


# ocrmypdf exit codes that are about the machine, not the scan: 3 missing
# dependency, 5 file access, 130 interrupted; negative is a signal (OOM kill).
TOOL_EXITS = {3, 5, 130}


def doc_specific(err):
    """An OCR failure that is about this scan, so retrying it tomorrow is pointless."""
    m = re.match(r"exit (-?\d+):", str(err))
    if m:
        code = int(m.group(1))
        return code >= 0 and code not in TOOL_EXITS
    return True


def find_unextracted(years=None, slugs=None):
    """Scanned docs worth OCR: a too_short/garbled marker, a PDF beside it, no record.

    Walks every enabled agency's documents dir (Oceanside alone was the old scope).
    A doc whose PDF was never kept cannot be OCR'd here; redownload_skipped.py
    covers Oceanside's. years filters on the doc index meeting date.
    """
    docs = []
    for slug in sorted(slugs or load_agencies(enabled_only=True)):
        ddir = agency_docs_dir(slug)
        if not ddir.exists():
            continue
        # Always read: the dates filter --year and order the queue newest first.
        idx = {}
        ip = agency_data_dir(slug) / "doc-index.json"
        if ip.exists():
            try:
                idx = json.loads(ip.read_text()).get("documents", {})
            except (json.JSONDecodeError, OSError, AttributeError):
                idx = {}
        for sp in sorted(ddir.glob("*.txt.skip")):
            fname = sp.name[:-len(".skip")]
            stem = fname[:-4]
            d = (idx.get(fname) or {}).get("meeting_date", "")
            if years and not any(d.startswith(y) for y in years):
                continue
            reason = skip_reason(sp)
            if reason not in OCR_REASONS:
                continue
            pdf_path = ddir / (stem + ".pdf")
            if not pdf_path.exists() or (STRUCTURED_DIR / (stem + ".json")).exists():
                continue
            docs.append({"fname": fname, "stem": stem, "pdf": pdf_path, "date": d,
                         "reason": reason, "dir": ddir})
    return docs


def mark_failed(skip_path, err):
    """Record a failed OCR so the nightly run does not retry the same scan forever."""
    try:
        data = json.loads(skip_path.read_text())
    except (json.JSONDecodeError, OSError):
        data = {}
    data.update({"reason": "ocr_failed", "ocr_error": str(err)[:200],
                 "ocr_at": datetime.now().isoformat()})
    skip_path.write_text(json.dumps(data))


def ocr_pdf(pdf_path, txt_path):
    env = tool_env()
    timeout = ocr_timeout(page_count(pdf_path, env), pdf_path)
    with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as tmp_txt:
        tmp_txt_path = tmp_txt.name

    try:
        # Only the sidecar text is kept, so no output PDF: building one cost a
        # 638-page packet 10+ minutes and a 690 MB temp file after OCR was done.
        result = subprocess.run(
            [sys.executable, "-m", "ocrmypdf",
             "--force-ocr", "--sidecar", tmp_txt_path,
             "--output-type", "none", "--optimize", "0",
             "--skip-big", "50",
             str(pdf_path), "-"],
            capture_output=True, text=True, timeout=timeout, env=env
        )
        if result.returncode != 0:
            return None, f"exit {result.returncode}: {result.stderr[-200:]}"

        if os.path.exists(tmp_txt_path):
            text = open(tmp_txt_path).read().strip()
            if len(text) < 50:
                return None, f"too short ({len(text)} chars)"
            existing = 0
            if txt_path.exists():
                existing = len(txt_path.read_text(errors="replace").strip())
            if len(text) <= existing:
                return None, f"OCR text ({len(text)}) not longer than existing ({existing})"
            txt_path.write_text(text)
            return len(text), None
        return None, "no sidecar output"
    except subprocess.TimeoutExpired:
        return None, f"timeout ({timeout}s)"
    finally:
        if os.path.exists(tmp_txt_path):
            os.unlink(tmp_txt_path)


def main():
    parser = argparse.ArgumentParser(description="OCR scanned PDFs")
    parser.add_argument("--year", nargs="+", help="Only docs from these meeting years")
    parser.add_argument("--agency", nargs="+", help="Only these agency slugs")
    parser.add_argument("--minutes", type=float,
                        help="Stop starting new docs after this many minutes")
    parser.add_argument("--limit", type=int, help="At most this many docs")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    docs = priority_first(find_unextracted(args.year, args.agency))
    if args.limit:
        docs = docs[:args.limit]
    print(f"Found {len(docs)} skipped docs ({'/'.join(OCR_REASONS)}) with a PDF")

    if args.dry_run:
        for d in docs:
            print(f"  {d['fname']} [{d['reason']}] ({d['pdf'].stat().st_size // 1024}KB)")
        return

    missing = check_tools(tool_env())
    if missing:
        print(f"ERROR: missing tools: {', '.join(missing)} (set OCR_TOOLS_PATH to add a PATH dir)")
        sys.exit(1)

    deadline = time.monotonic() + args.minutes * 60 if args.minutes else None
    ok = fail = skip_cleared = tool_errors = 0
    for i, doc in enumerate(docs, 1):
        if deadline and time.monotonic() > deadline:
            print(f"Out of time: {len(docs) - i + 1} left for the next run")
            break
        fname = doc["fname"]
        txt_path = doc["dir"] / fname
        skip_path = doc["dir"] / (fname + ".skip")

        print(f"[{i}/{len(docs)}] {fname}...", end=" ", flush=True)

        chars, err = ocr_pdf(doc["pdf"], txt_path)
        if err and not doc_specific(err):
            # ocrmypdf itself failed (missing ghostscript, full /tmp, OOM): not
            # this scan's fault, so leave its marker for the next run.
            print(f"TOOL ERROR: {err}")
            tool_errors += 1
            if tool_errors >= 3:
                print("ERROR: OCR failing on every doc; stopping")
                sys.exit(1)
            continue
        tool_errors = 0
        if chars:
            print(f"{chars} chars")
            ok += 1
            if doc["reason"] in CLEAR_REASONS and chars >= MIN_CLEAR_CHARS \
                    and skip_path.exists():
                skip_path.unlink()
                skip_cleared += 1
        else:
            print(f"FAIL: {err}")
            fail += 1
            mark_failed(skip_path, err)

    print(f"\nDone: {ok} OCR'd, {fail} failed, {skip_cleared} skip markers cleared")


if __name__ == "__main__":
    main()
