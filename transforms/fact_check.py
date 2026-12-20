#!/usr/bin/env python3
"""Check an extraction record's facts against the document it came from.

The extraction is a model's reading of the text. Sampled 2026-12 against the
source: 9% of key_quotes were not in the document, 2% of unit counts were not
either, and a handful of voter names were descriptions ("remaining five
commissioners"). Nothing downstream could tell a checked fact from a guess.

Each check is a plain text lookup, no model:
  - key_quotes: the quote, normalized, is in the text, or at least half its
    6-word runs are (OCR and transcript noise). A failure moves the quote to
    key_quotes_unverified, out of the record the ledger reads.
  - council_positions: the member's surname is in the text, else the position
    moves to council_positions_unverified.
  - votes: every yes/no/abstain surname is in the text, and a "4-1" result
    matches the yes and no list lengths when the lists are given. A failure
    stays in the record, flagged with _unverified: [reasons].
  - housing_items: a unit count appears as a number in the text, else the item
    is flagged _unverified: ["units"]. It is not dropped: a total can be
    computed (248 townhomes + 46 affordable = 294).

record["fact_check"] holds the counts. Extraction calls check_record on every
new record; run this file to check the records already on disk.

Usage:
    python transforms/fact_check.py            # records not yet checked
    python transforms/fact_check.py --force    # all records
    python transforms/fact_check.py --stats
"""

import argparse
import json
import os
import re
import sys
import unicodedata
from collections import Counter
from itertools import pairwise
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
from civic_utils import DATA_DIR, all_docs_dirs
import config
from transforms import caption_cleanup

STRUCTURED_DIR = DATA_DIR / "structured"
TRANSCRIPTS_DIR = DATA_DIR / "transcripts"
NOT_RECORDS = {"extraction-state.json", "meetings-state.json", "document-dates.json",
               "extraction-failures.json"}
RUN = 6                # words per run for the fuzzy quote check
RUN_SHARE = 0.5        # share of runs that must be in the text
_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "phd", "esq"}


def norm(s):
    s = re.sub(r"(?<=\w)['\u2018\u2019\u02bc`](?=\w)", "", str(s))  # O'Hara, O’Hara -> OHara
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


_PARTICLES = {"de", "del", "la", "le", "van", "von", "san", "mc"}


def surname(name):
    """Last name as normalized words: "O'Hara" -> "ohara", "San Antonio" kept."""
    name = re.sub(r"\(.*?\)", " ", str(name or ""))  # "Lawson-Remer (absent)"
    words = [w for w in norm(name).split() if w not in _SUFFIXES]
    if not words:
        return ""
    i = len(words) - 1
    while i > 0 and words[i - 1] in _PARTICLES:
        i -= 1
    return " ".join(words[i:])


def quote_body(q):
    """The quoted words, without the attribution a model often appends."""
    m = re.search(r"[\"“](.{20,}?)[\"”]", q) or re.search(r"(?<!\w)['‘](.{20,}?)['’](?!\w)", q)
    if m:
        return m.group(1)
    q = re.sub(r"^[A-Z][\w.' -]{0,40}:\s+", "", q)  # "Mayor Sanchez: ..."
    return re.split(r"\s+[—–]\s+|\s+-\s+", q)[0]


def quote_found(q, text_n):
    n = norm(quote_body(q))
    if len(n) < 20 or n in text_n:
        return True
    words = n.split()
    if len(words) <= RUN:
        return False
    runs = [" ".join(words[i:i + RUN]) for i in range(len(words) - RUN + 1)]
    if sum(r in text_n for r in runs) / len(runs) >= RUN_SHARE:
        return True
    return in_order_nearby(words, text_n)


def in_order_nearby(words, text_n, spread=3, pair_share=0.6):
    """Every word of the quote, in order, within `spread` times its length.

    pdftotext -layout interleaves two-column pages line by line, so a real
    sentence arrives with the other column's words between its pieces.
    """
    pairs = [f"{a} {b}" for a, b in pairwise(words)]
    if sum(p in text_n for p in pairs) / len(pairs) < pair_share:
        return False  # a made-up sentence of common words rarely keeps its pairs
    tokens = text_n.split()
    anchor = max(words, key=len)
    window = spread * len(words)
    for i, t in enumerate(tokens):
        if t != anchor:
            continue
        lo = max(0, i - window)
        span = tokens[lo:i + window]
        k = 0
        for tok in span:
            if tok == words[k]:
                k += 1
                if k == len(words):
                    return True
    return False


def name_found(name, text_n):
    s = surname(name)
    return bool(s) and f" {s} " in text_n


def units_found(units, raw):
    try:
        u = int(units)
    except (TypeError, ValueError):
        return True
    if u <= 0:
        return True
    pat = f"{u:,}".replace(",", ",?")
    return bool(re.search(rf"(?<![\d,.]){pat}(?![\d])", raw))


def tally_matches(v):
    """A "4-1" result agrees with the named voters.

    Names are often partial (a 5-0 vote with only the mover and seconder
    named), so fewer names than the tally is fine. More yes names than yes
    votes, or named no votes that differ from the no count, is not.
    """
    result = str(v.get("result") or "")
    m = re.match(r"\s*(?:approved|adopted|passed|carried)\w*\s+(\d{1,2})\s*-\s*(\d{1,2})\b",
                 result, re.IGNORECASE)
    if not m:
        return True  # "denied 3-1" can be either way round; dates and resolution numbers are not tallies
    ayes, noes = int(m.group(1)), int(m.group(2))
    yes = {n for n in (v.get("yes") or []) if isinstance(n, str)}
    no = {n for n in (v.get("no") or []) if isinstance(n, str)}
    return len(yes) <= ayes and len(no) <= noes and not (noes == 0 and no)


def _as_list(v):
    return v if isinstance(v, list) else ([] if v is None else [v])


def check_record(record, raw):
    """Check `record` against source text `raw` in place; return the summary."""
    for k in ("key_quotes", "council_positions", "votes", "housing_items"):
        record[k] = _as_list(record.get(k))
    text_n = " " + norm(raw) + " "
    c = Counter()

    kept, moved = [], []
    for q in record.get("key_quotes") or []:
        ok = not isinstance(q, str) or quote_found(q, text_n)
        (kept if ok else moved).append(q)
    record["key_quotes"] = kept
    if moved:
        record["key_quotes_unverified"] = moved
    c["quotes"] += len(kept) + len(moved)
    c["quotes_failed"] += len(moved)

    kept, moved = [], []
    for p in record.get("council_positions") or []:
        # A position with no member name has nothing to check: keep it.
        ok = not isinstance(p, dict) or not p.get("member") or name_found(p["member"], text_n)
        (kept if ok else moved).append(p)
    record["council_positions"] = kept
    if moved:
        record["council_positions_unverified"] = moved
    c["positions"] += len(kept) + len(moved)
    c["positions_failed"] += len(moved)

    for v in record.get("votes") or []:
        if not isinstance(v, dict):
            continue
        reasons = []
        names = [n for k in ("yes", "no", "abstain") for n in (v.get(k) or [])
                 if isinstance(n, str)]
        if any(not name_found(n, text_n) for n in names):
            reasons.append("names")
        if not tally_matches(v):
            reasons.append("tally")
        _flag(v, reasons)
        c["votes"] += 1
        c["votes_failed"] += bool(reasons)

    for h in record.get("housing_items") or []:
        if not isinstance(h, dict) or not h.get("units"):
            continue
        reasons = [] if units_found(h["units"], raw) else ["units"]
        _flag(h, reasons)
        c["units"] += 1
        c["units_failed"] += bool(reasons)

    summary = dict(sorted(c.items()))
    record["fact_check"] = summary
    return summary


def _flag(item, reasons):
    if reasons:
        item["_unverified"] = reasons
    else:
        item.pop("_unverified", None)


def _restore(record):
    """Undo an earlier check so a re-check starts from what the model wrote."""
    for k in ("key_quotes", "council_positions"):
        record[k] = _as_list(record.get(k)) + _as_list(record.pop(f"{k}_unverified", None))


def source_text(record):
    """The text a record was extracted from, or None if it is not on disk."""
    name = record.get("_source")
    if not name:
        return None
    dirs = [TRANSCRIPTS_DIR] if record.get("_source_type") == "transcript" else []
    for d in dirs + list(all_docs_dirs()) + [TRANSCRIPTS_DIR]:
        p = Path(d) / name
        if p.is_file():
            text = p.read_text(errors="replace")
            mid = name[:-len("-transcript.txt")] if name.endswith("-transcript.txt") else None
            if mid and caption_cleanup.is_caption(mid, DATA_DIR / "captions-state.json"):
                # Extraction read the repaired text; check against the same text.
                hit = next(iter(DATA_DIR.glob(f"*/meetings/{mid}/meeting.json")), None)
                slug = hit.parent.parent.parent.name if hit else None
                text, _ = caption_cleanup.prepare(text, slug, config.get("figures/known_figures", {}))
            return text
    return None


def iter_records():
    for jf in sorted(STRUCTURED_DIR.glob("*.json")):
        if jf.name in NOT_RECORDS:
            continue
        try:
            r = json.loads(jf.read_text())
        except (json.JSONDecodeError, OSError):
            continue
        if isinstance(r, dict) and "votes" in r:
            yield jf, r


def cmd_check(force):
    totals, checked, missing = Counter(), 0, 0
    for jf, r in iter_records():
        if "fact_check" in r and not force:
            continue
        raw = source_text(r)
        if raw is None:
            missing += 1
            continue
        _restore(r)
        totals.update(check_record(r, raw))
        tmp = jf.with_name(jf.name + ".tmp")
        tmp.write_text(json.dumps(r, indent=2, default=str))
        os.replace(tmp, jf)
        checked += 1
    print(f"Checked {checked} records ({missing} with no source text on disk)")
    _print(totals)


def cmd_stats():
    totals, n = Counter(), 0
    for _, r in iter_records():
        if "fact_check" in r:
            totals.update(r["fact_check"])
            n += 1
    print(f"{n} records checked")
    _print(totals)


def _print(t):
    for k in ("quotes", "positions", "votes", "units"):
        if t[k]:
            print(f"  {k}: {t[k + '_failed']} of {t[k]} failed ({100 * t[k + '_failed'] / t[k]:.1f}%)")


def main():
    ap = argparse.ArgumentParser(description="Check extracted facts against source text")
    ap.add_argument("--force", action="store_true", help="Re-check every record")
    ap.add_argument("--stats", action="store_true", help="Totals over checked records")
    args = ap.parse_args()
    if args.stats:
        cmd_stats()
    else:
        cmd_check(args.force)


if __name__ == "__main__":
    main()
