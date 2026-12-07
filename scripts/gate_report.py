#!/usr/bin/env python3
"""How would the decision gate have done on documents we already extracted?

Joins data/pipeline/decision-gate.jsonl with data/structured/*.json. A record
with no vote, housing item, fiscal item, legal flag or official's position is
"empty"; the rest are "useful", and "housing" if they have a housing item.
For each threshold it prints how many empty documents the gate would skip and
how many useful and housing ones it would lose. Labels are extraction output,
not a person's judgment.

  python3 scripts/gate_report.py              # the table, from logged scores
  python3 scripts/gate_report.py --backfill   # first score unscored extracted docs
                                              # (about $0.19 per 1,000)
"""

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from civic_utils import agency_docs_dir, load_agencies
from transforms import decision_gate
from transforms.extract_structured import STRUCTURED_DIR

USEFUL_FIELDS = ("votes", "housing_items", "fiscal_items", "legal_flags", "council_positions")
THRESHOLDS = (0.05, 0.1, 0.15, 0.2, 0.25, 0.3)


def label(record):
    if record.get("housing_items"):
        return "housing"
    return "useful" if any(record.get(k) for k in USEFUL_FIELDS) else "empty"


def extracted_docs():
    """(label, source path, agency) for each extracted document whose text is on disk."""
    sources = {}
    for slug in load_agencies(enabled_only=False):
        d = agency_docs_dir(slug)
        if d.exists():
            for f in d.glob("*.txt"):
                sources[f.name] = (f, slug)
    out = []
    for jf in sorted(STRUCTURED_DIR.glob("*.json")):
        try:
            rec = json.loads(jf.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(rec, dict) or rec.get("_source_type") != "doc":
            continue
        src = sources.get(rec.get("_source", ""))
        if src:
            out.append((label(rec), src[0], src[1]))
    return out


def table(rows, thresholds=THRESHOLDS):
    """rows: (label, p), p None for a document the gate never skips. One dict per threshold."""
    n = {k: sum(1 for lab, _ in rows if lab == k) for k in ("empty", "useful", "housing")}
    out = []
    for t in thresholds:
        low = [lab for lab, p in rows if p is not None and p < t]
        out.append({"threshold": t, "empty_skipped": low.count("empty"),
                    "useful_lost": low.count("useful"), "housing_lost": low.count("housing"),
                    **{f"n_{k}": v for k, v in n.items()}})
    return out


def backfill(docs, cache, gate, workers=8):
    todo = []
    for lab, path, agency in docs:
        text = path.read_text(errors="replace")
        if decision_gate.text_key(text) not in cache:
            todo.append((text, path.name, agency))
    print(f"Backfill: {len(todo)} to score (~${len(todo) * 0.00019:.2f})", flush=True)

    def one(item):
        return item, decision_gate.score(item[0], item[2])

    done = failed = 0
    with ThreadPoolExecutor(workers) as ex:
        for (text, name, agency), p in ex.map(one, todo):
            if p is None:
                failed += 1
                if failed >= 20 and failed > done:
                    print("Backfill: too many failures, stopping", file=sys.stderr)
                    break
                continue
            k = decision_gate.text_key(text)
            cache[k] = p
            gate._log({"key": k, "source": name, "agency": agency, "p": round(p, 4),
                       "model": decision_gate.MODEL, "q": decision_gate.QUESTION_ID,
                       "run_id": "gate-backfill"})
            done += 1
            if done % 500 == 0:
                print(f"  {done} scored", flush=True)
    print(f"Backfill: {done} scored, {failed} failed")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--backfill", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    docs = extracted_docs()
    gate = decision_gate.Gate()
    cache = decision_gate.load_cache()
    if args.backfill:
        backfill(docs, cache, gate)
    rows = []
    for lab, path, _ in docs:
        text = path.read_text(errors="replace")
        p = cache.get(decision_gate.text_key(text))
        if p is None:
            continue
        # Mirror enforce: a document the model only sampled is never skipped.
        rows.append((lab, p if len(text) <= decision_gate.MAX_SKIP_CHARS else None))
    result = table(rows)
    if args.json:
        print(json.dumps(result))
        return
    print(f"{len(rows)} of {len(docs)} extracted documents scored "
          f"(question {decision_gate.QUESTION_ID})")
    print(f"{'cut':>5} {'empty skipped':>15} {'useful lost':>13} {'housing lost':>14}")
    def pct(a, b):
        return f"{a} ({100 * a / max(1, b):.1f}%)"

    for r in result:
        print(f"{r['threshold']:>5} {pct(r['empty_skipped'], r['n_empty']):>15} "
              f"{pct(r['useful_lost'], r['n_useful']):>13} "
              f"{pct(r['housing_lost'], r['n_housing']):>14}")


if __name__ == "__main__":
    main()
