#!/usr/bin/env python3
"""Decision-model gate in front of claude -p extraction.

Why: the rule-based filter in triage.py passes almost everything. Measured
2026-12-06 on 260 already-extracted documents, it let through 98 of 100 that
extraction later marked procedural_only. Google's gemini-decision-1, a typed
decision model reached through OpenRouter's System One endpoint, separated
substantive from procedural best of eight models tried (AUC 0.868) and was the
most stable when the question was reworded. Report:
https://reports.lacrx.com/2026-12-06-which-decision-model-to-use-gemini-decision-1.html

The gate asks one topic-neutral question: would extraction find anything it
looks for (votes, housing items, dollar amounts, legal issues, officials'
positions)? Triage stays topic-neutral by design; housing interpretation
belongs in yimby.analysis. On 330 extracted documents (2026-12-06) this
question scored AUC 0.918 against what extraction found, where v1's "is there
a substantive action?" scored 0.843. Report:
https://reports.lacrx.com/2026-12-06-where-decision-models-pay-off.html

Only documents of up to 12,000 characters, which the model reads in full, are
scored or skipped. Longer ones are always extracted: from a sample the model
misses a buried housing item in an EIR appendix or a traffic study.

Modes, from DECISION_GATE in .env or the environment:
  off      no calls
  shadow   score and log every document, never skip (the default)
  enforce  skip a document whose probability is below DECISION_GATE_THRESHOLD

The gate fails open: no key, a timeout or a bad response means extract as
before. It can only remove work, never block it.

Every score is appended to data/pipeline/decision-gate.jsonl, keyed by a hash
of the text and the question version, so a document is scored once per
question. scripts/gate_report.py compares the log with extraction results.

A skipped document gets no skip marker, so it stays in the queue (re-checked
from the cache at no cost) and a changed threshold can revisit it. The doctor
and --tally read the same cache through cached_skip(), so in enforce mode they
count it as a skip, not backlog, without calling the API.
"""

import hashlib
import json
import os
from pathlib import Path

import requests

from civic_utils import DATA_DIR, report_exception, run_id

ENDPOINT = "https://openrouter.ai/api/v1/systemone"
MODEL = "google/gemini-decision-1"
# Backfill of 9,929 extracted documents (2026-12-06), short ones only: 0.1
# skipped 784 of 1,664 empty, lost 0 of 769 housing and 50 of 2,421 other
# useful. 0.15 lost 2 housing and 96 useful. Change it only after
# scripts/gate_report.py shows what the new cut would lose.
DEFAULT_THRESHOLD = 0.1
MAX_STATE_CHARS = 12000
# Only a document the model read in full can be skipped. On longer ones it sees a
# sample and misses buried items: at 0.15 the backfill would have lost 36 housing
# documents over 60,000 characters (EIR appendices, traffic studies).
MAX_SKIP_CHARS = MAX_STATE_CHARS
TIMEOUT_S = 30
# After this many failures in a row the gate stops calling for the rest of the run, so an
# OpenRouter outage costs a few timeouts, not 30 seconds on every document.
MAX_CONSECUTIVE_FAILURES = 3
LOG_PATH = DATA_DIR / "pipeline" / "decision-gate.jsonl"

# Bump QUESTION_ID whenever the wording changes: cached scores are per question.
QUESTION_ID = "worth-v2"
QUESTION = {
    "worth": {
        "type": "noul",  # System One's wire name for a yes/no question
        "instructions": (
            "A watchdog extracts these from local-government meeting documents: votes "
            "taken, housing or land-use items, spending and contracts with dollar amounts, "
            "legal issues, and positions taken by named officials. Would extracting this "
            "document find at least one of those?"
        ),
        "criteria": {
            "true": "At least one vote, housing item, dollar amount, legal issue or "
                    "official's position",
            "false": "Nothing of that kind: boilerplate, notices, cover pages, procedure only",
        },
    }
}


def mode():
    m = os.environ.get("DECISION_GATE", "shadow").strip().lower()
    return m if m in ("off", "shadow", "enforce") else "shadow"


def threshold():
    try:
        return float(os.environ.get("DECISION_GATE_THRESHOLD", DEFAULT_THRESHOLD))
    except ValueError:
        return DEFAULT_THRESHOLD


def sample(text):
    """Start, middle and end of a long document, as triage.predict_relevance does."""
    if len(text) <= MAX_STATE_CHARS:
        return text
    mid = len(text) // 2
    return text[:5000] + "\n[...]\n" + text[mid - 1500:mid + 1500] + "\n[...]\n" + text[-4000:]


def text_key(text):
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def load_cache(path=None):
    """Scores already logged, by text key. A torn last line is ignored."""
    path = Path(path or LOG_PATH)
    cache = {}
    if not path.exists():
        return cache
    for line in path.read_text().splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if (rec.get("model") == MODEL and rec.get("q") == QUESTION_ID
                and isinstance(rec.get("p"), (int, float))):
            cache[rec["key"]] = rec["p"]
    return cache


def score(text, agency="", session=None):
    """Probability that extraction would find something, or None if the call failed."""
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        return None
    body = {"model": MODEL, "state": {"agency": agency, "document": sample(text)},
            "questions": QUESTION}
    try:
        r = (session or requests).post(
            ENDPOINT, json=body, timeout=TIMEOUT_S,
            headers={"Authorization": f"Bearer {key}"})
        r.raise_for_status()
        p = r.json()["answers"]["worth"]["noul"]
        return float(p) if 0.0 <= float(p) <= 1.0 else None
    except Exception as e:  # fail open: any error means extract as before
        report_exception(e, phase="decision_gate")
        return None


class Gate:
    """One per extraction run. decide() returns (skip, p)."""

    def __init__(self, log_path=None):
        self.mode = mode()
        self.threshold = threshold()
        self.log_path = Path(log_path or LOG_PATH)
        self.cache = load_cache(self.log_path) if self.mode != "off" else {}
        self.calls = self.failures = self.skipped = self.streak = 0

    def decide(self, text, source_name, agency=""):
        if self.mode == "off" or len(text) > MAX_SKIP_CHARS:
            return False, None
        k = text_key(text)
        p = self.cache.get(k)
        if p is None:
            if self.streak >= MAX_CONSECUTIVE_FAILURES:
                return False, None
            self.calls += 1
            p = score(text, agency)
            if p is None:
                self.failures += 1
                self.streak += 1
                return False, None
            self.streak = 0
            self.cache[k] = p
            self._log({"key": k, "source": source_name, "agency": agency, "p": round(p, 4),
                       "model": MODEL, "q": QUESTION_ID, "run_id": run_id()})
        skip = self._skips(text, p)
        if skip:
            self.skipped += 1
        return skip, p

    def cached_skip(self, text):
        """Would decide() skip this text, from the cache alone? Never calls the API,
        so the doctor and --tally can count gate skips for free."""
        return self._skips(text, self.cache.get(text_key(text)))

    def _skips(self, text, p):
        return (self.mode == "enforce" and p is not None and p < self.threshold
                and len(text) <= MAX_SKIP_CHARS)

    def _log(self, rec):
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a") as f:
                f.write(json.dumps(rec) + "\n")
        except OSError as e:
            report_exception(e, phase="decision_gate_log")

    def summary(self):
        if self.mode == "off":
            return ""
        return (f", decision gate {self.mode}: {self.calls} scored, {self.failures} failed open"
                + (f", {self.skipped} skipped" if self.mode == "enforce" else ""))
