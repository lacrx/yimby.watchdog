#!/usr/bin/env python3
"""Have a model reread the source to confirm each housing vote and unit count
belongs to the item it is attached to.

fact_check.py confirms that a number or name appears in the document. It cannot
tell that the 206 units are the Mission Ave project and not the one on the next
agenda item, or that "approved 4-1" was this item's vote. This pass sends the
passages around each fact, with the facts, to `claude -p` (subscription) and
asks for a verdict per fact:

  supported   the passage ties the fact to this item
  wrong_item  the number or vote is in the text but belongs to another item
  not_found   the passage does not support it

A fact that is not supported keeps its place and gains `_reader` (the verdict
and the model's one-line reason). The ledger shows it beside the fact. Records
dated before 2020 are out of scope. Each record is read once; the record gets
`reader_check` with the model and date, and a re-extraction replaces it.

Usage:
    python transforms/fact_verify.py                # unread records, newest first
    python transforms/fact_verify.py --minutes 20   # stop starting new records after 20 min
    python transforms/fact_verify.py --limit 5 --dry-run   # print prompts, call nothing
    python transforms/fact_verify.py --stats
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from bisect import bisect_left, bisect_right
from collections import Counter
from datetime import datetime
from itertools import islice
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from civic_utils import claude_p_command
from transforms.fact_check import iter_records, source_text

MODEL = os.environ.get("FACT_VERIFY_MODEL", "sonnet")
SINCE = "2020"
WINDOW = 1500          # characters of source on each side of an anchor
MAX_EXCERPT = 40_000   # characters of source per record sent to the model
VERDICTS = ("supported", "wrong_item", "not_found")
# Bump when the reading changes enough that earlier verdicts should be redone.
VERSION = 2

# Same filter the ledger uses to decide a vote is a housing vote.
_HOUSING = re.compile(
    r"\b(housing|affordab\w*|inclusionary|in-lieu|density|zon(e|es|ing)|rezon\w*|upzon\w*"
    r"|land use|general plan|specific plan|entitle\w*|subdivision|rhna|tenants?"
    r"|evict\w*|adus?|accessory dwelling|dwelling units?|impact fees?|homeless\w*"
    r"|lcpa?|local coastal|housing element|townhomes?|condo\w*|apartments?|units?|homes"
    r"|final map|tentative map|tract|development plan|shelter)\b", re.IGNORECASE)

# Words too common in a staff report to locate an item by.
_STOP = {"the", "a", "an", "of", "and", "or", "to", "for", "in", "on", "at", "by",
         "with", "from", "this", "that", "city", "council", "approve", "approved",
         "adopt", "adopted", "resolution", "ordinance", "item", "project"}

_LIMIT_PHRASES = ("session limit", "rate limit", "you've reached", "you've hit your",
                  "-hour limit", "usage limit", "weekly limit", "limit · resets",
                  "limit - resets", "new session to continue")


class LimitHit(Exception):
    """The subscription limit was reached: stop the run, finish tomorrow."""


def facts_of(record):
    """[(kind, index, item)] for the facts this pass reads: housing votes, unit counts."""
    out = []
    for i, v in enumerate(record.get("votes") or []):
        if isinstance(v, dict) and _HOUSING.search(str(v.get("item") or "")):
            out.append(("vote", i, v))
    for i, h in enumerate(record.get("housing_items") or []):
        if isinstance(h, dict) and h.get("units"):
            out.append(("housing", i, h))
    return out


def describe(kind, item):
    if kind == "vote":
        return f'VOTE on "{item.get("item", "")}": {item.get("result", "")}'
    where = item.get("address") or ""
    return (f'UNITS: {item.get("units")} units, {item.get("description", "")[:300]}'
            + (f" ({where})" if where else ""))


_NUMBER_WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty"]


def anchors(kind, item):
    """[(text, weight)] to find this fact's passage by. A phrase that states the
    fact ("8 units", "4-0") outweighs a bare number or a project name."""
    out = []
    if kind == "housing":
        u = item.get("units")
        nums = [str(u)] + ([f"{u:,}"] if isinstance(u, int) and u >= 1000 else [])
        if isinstance(u, int) and 0 <= u < len(_NUMBER_WORDS):
            nums.append(_NUMBER_WORDS[u])
        for n in nums:
            out.append((n, 1))
            out += [(f"{n}{sep}{w}", 3) for sep in (" ", "-")
                    for w in ("unit", "units", "homes", "lots", "dwelling")]
        if item.get("address"):
            out.append((str(item["address"]), 2))
        text = str(item.get("description") or "")
    else:
        m = re.search(r"\b(\d+)\s*-\s*(\d+)\b", str(item.get("result") or ""))
        if m:
            out.append((f"{m.group(1)}-{m.group(2)}", 3))
        text = str(item.get("item") or "")
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z'-]{3,}", text) if w.lower() not in _STOP]
    out += [(w, 1) for w in sorted(set(words), key=len, reverse=True)[:4]]
    return [(a, w) for a, w in out if a]


def _positions(low, anchor, cap=400):
    pattern = (r"(?<![\w,.])" + re.escape(anchor.lower()) + r"(?![\w,])"
               if anchor[0].isdigit() else re.escape(anchor.lower()))
    return [m.start() for m in islice(re.finditer(pattern, low), cap)]


def best_spots(low, anchor_list, window, keep=2):
    """Positions where the most distinct anchors of one fact fall within `window`.

    A long packet names a project in its table of contents, every staff report
    header and every attachment; the place that also has the unit count or the
    tally nearby is the one that says it.
    """
    hits = [(sorted(_positions(low, a)), w) for a, w in anchor_list]
    scored = []
    for pos in {p for h, _ in hits for p in h}:
        score = sum(w for h, w in hits
                    if h and bisect_left(h, pos - window) < bisect_right(h, pos + window))
        scored.append((score, -pos, pos))
    scored.sort(reverse=True)
    picked = []
    for _, _, pos in scored:
        if all(abs(pos - q) > 2 * window for q in picked):
            picked.append(pos)
        if len(picked) == keep:
            break
    return picked


def excerpt(raw, fact_list, window=WINDOW, cap=MAX_EXCERPT):
    """The source passages that best place each fact, in document order.

    Returns (text, whole): whole is True when the full document was sent.
    """
    if len(raw) <= cap:
        return raw, True
    low = raw.lower()
    spans = []
    for kind, _, item in fact_list:
        for pos in best_spots(low, anchors(kind, item), window):
            spans.append((max(0, pos - window), min(len(raw), pos + window)))
    if not spans:
        return raw[:cap], False
    spans.sort()
    merged = [list(spans[0])]
    for s, e in spans[1:]:
        if s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    parts, used = [], 0
    for s, e in merged:
        if used >= cap:
            break
        chunk = raw[s:min(e, s + cap - used)]
        parts.append(chunk)
        used += len(chunk)
    return "\n[...]\n".join(parts), False


def build_prompt(record, fact_list, text):
    lines = [f"{n}. {describe(kind, item)}" for n, (kind, _, item) in enumerate(fact_list, 1)]
    return (
        "Below are passages from a government meeting document "
        f"({record.get('agency', '')}, {record.get('date', '')}), and facts another "
        "reader extracted from it. For each fact, decide from the passages alone:\n"
        "- supported: the passages tie this number or vote to this item\n"
        "- wrong_item: the number or vote appears, but belongs to a different item, "
        "project or motion\n"
        "- not_found: the passages do not support it\n"
        "A unit count that is a correct sum of numbers given for this item is supported. "
        "A vote tally recorded for the item in the minutes is supported.\n\n"
        'Answer with JSON only: {"facts": [{"n": 1, "verdict": "...", '
        '"reason": "under 20 words"}]}\n\n'
        "FACTS:\n" + "\n".join(lines) + "\n\nPASSAGES:\n" + text
    )


def call_model(prompt, timeout=300):
    cmd, env = claude_p_command()
    cmd += ["--model", MODEL]
    result = subprocess.run(cmd, input=prompt, capture_output=True, text=True,
                            timeout=timeout, env=env, check=False)
    out = result.stdout.strip()
    said = (out + " " + result.stderr).lower().replace("’", "'")
    if result.returncode != 0 or not out:
        if any(p in said for p in _LIMIT_PHRASES):
            raise LimitHit(said[:200])
        raise RuntimeError(f"claude -p exit {result.returncode}: {result.stderr[:200] or out[:200]}")
    return out


def parse_verdicts(out, count):
    """{n: (verdict, reason)} from the model's JSON; unknown or missing facts are left out."""
    m = re.search(r"\{.*\}", out, re.DOTALL)
    if not m:
        raise ValueError(f"no JSON in reply: {out[:200]}")
    data = json.loads(m.group(0))
    got = {}
    for f in data.get("facts") or []:
        if not isinstance(f, dict):
            continue
        n, verdict = f.get("n"), f.get("verdict")
        if isinstance(n, int) and 1 <= n <= count and verdict in VERDICTS:
            got[n] = (verdict, str(f.get("reason") or "")[:200])
    return got


def apply_verdicts(record, fact_list, verdicts, whole=True):
    """Mark facts the reread doubts. "not_found" counts only when the model saw
    the whole document: in an excerpt, it may only mean the passage was missed."""
    tally = Counter()
    for n, (_, _, item) in enumerate(fact_list, 1):
        verdict, reason = verdicts.get(n, ("unanswered", ""))
        if verdict == "not_found" and not whole:
            verdict = "not_in_excerpt"
        tally[verdict] += 1
        if verdict in ("wrong_item", "not_found"):
            item["_reader"] = f"{verdict.replace('_', ' ')}: {reason}".rstrip(": ")
        else:
            item.pop("_reader", None)
    today = datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()
    record["reader_check"] = {"v": VERSION, "model": MODEL, "at": today, **tally}
    return tally


def candidates(force=False):
    """(path, record, facts) for 2020+ records with facts to read, newest first."""
    out = []
    for jf, r in iter_records():
        if str(r.get("date") or "")[:4] < SINCE:
            continue
        if (r.get("reader_check") or {}).get("v") == VERSION and not force:
            continue
        fl = facts_of(r)
        if fl:
            out.append((jf, r, fl))
    out.sort(key=lambda t: str(t[1].get("date") or ""), reverse=True)
    return out


def write_record(jf, record):
    tmp = jf.with_name(jf.name + ".tmp")
    tmp.write_text(json.dumps(record, indent=2, default=str))
    os.replace(tmp, jf)


def cmd_verify(args):
    todo = candidates(args.force)
    if args.limit:
        todo = todo[:args.limit]
    print(f"{len(todo)} records to read ({MODEL})")
    deadline = time.monotonic() + args.minutes * 60 if args.minutes else None
    totals, done, failed = Counter(), 0, 0
    for jf, r, fl in todo:
        if deadline and time.monotonic() > deadline:
            print(f"Out of time: {len(todo) - done - failed} left for the next run")
            break
        raw = source_text(r)
        if raw is None:
            continue
        text, whole = excerpt(raw, fl)
        prompt = build_prompt(r, fl, text)
        if args.dry_run:
            print(f"--- {jf.name} ({len(prompt)} chars)\n{prompt[:1500]}\n")
            continue
        try:
            verdicts = parse_verdicts(call_model(prompt), len(fl))
        except LimitHit as e:
            print(f"Usage limit reached, stopping: {e}")
            break
        except (RuntimeError, ValueError, subprocess.TimeoutExpired) as e:
            print(f"  {jf.name}: {e}")
            failed += 1
            if failed >= 5 and not done:
                raise SystemExit("5 failures before any success; stopping") from e
            continue
        t = apply_verdicts(r, fl, verdicts, whole)
        totals.update(t)
        write_record(jf, r)
        done += 1
        flagged = t["wrong_item"] + t["not_found"]
        print(f"  {jf.name}: {len(fl)} facts" + (f", {flagged} flagged" if flagged else ""))
    print(f"Read {done} records, {failed} failed: " +
          ", ".join(f"{k} {v}" for k, v in sorted(totals.items())))


def cmd_stats():
    t, recs, left = Counter(), 0, 0
    for _, r in iter_records():
        if str(r.get("date") or "")[:4] < SINCE:
            continue
        rc = r.get("reader_check")
        if rc and rc.get("v") == VERSION:
            recs += 1
            t.update({k: v for k, v in rc.items() if k not in ("v", "model", "at")})
        if (not rc or rc.get("v") != VERSION) and facts_of(r):
            left += 1
    print(f"{recs} records read, {left} still to read")
    for k, v in sorted(t.items()):
        print(f"  {k}: {v}")


def main():
    ap = argparse.ArgumentParser(description="Reread sources to confirm votes and unit counts")
    ap.add_argument("--minutes", type=float, help="stop starting new records after this long")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--force", action="store_true", help="reread records already read")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--stats", action="store_true")
    args = ap.parse_args()
    if args.stats:
        cmd_stats()
    else:
        cmd_verify(args)


if __name__ == "__main__":
    main()
