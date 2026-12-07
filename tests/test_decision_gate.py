#!/usr/bin/env python3
"""The decision gate fails open, skips only in enforce mode, and scores a text once.

    python3 -m unittest discover -s tests -v
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from transforms import decision_gate  # noqa: E402


def response(p):
    r = mock.Mock()
    r.raise_for_status.return_value = None
    # Shape of a real OpenRouter /api/v1/systemone reply, captured 2026-12-06.
    r.json.return_value = {"model": "google/gemini-decision-1-20261111",
                           "answers": {"substantive": {"type": "noul", "noul": p,
                                                       "confidence": 0.9}},
                           "usage": {"input_tokens": 180, "output_tokens": 0}}
    return r


class Gate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = Path(self.tmp.name) / "decision-gate.jsonl"
        self.env = mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "k"}, clear=False)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def gate(self, mode, threshold="0.15"):
        with mock.patch.dict(os.environ, {"DECISION_GATE": mode,
                                          "DECISION_GATE_THRESHOLD": threshold}):
            return decision_gate.Gate(log_path=self.log)

    def test_shadow_scores_but_never_skips(self):
        g = self.gate("shadow")
        with mock.patch.object(decision_gate.requests, "post", return_value=response(0.01)):
            self.assertEqual(g.decide("roll call", "a.txt"), (False, 0.01))
        self.assertEqual(json.loads(self.log.read_text())["p"], 0.01)

    def test_enforce_skips_below_threshold_only(self):
        g = self.gate("enforce")
        with mock.patch.object(decision_gate.requests, "post", return_value=response(0.05)):
            self.assertTrue(g.decide("roll call", "a.txt")[0])
        with mock.patch.object(decision_gate.requests, "post", return_value=response(0.6)):
            self.assertFalse(g.decide("motion to approve", "b.txt")[0])

    def test_errors_fail_open(self):
        g = self.gate("enforce")
        with mock.patch.object(decision_gate.requests, "post", side_effect=TimeoutError):
            self.assertEqual(g.decide("x", "a.txt"), (False, None))
        bad = response(0.0)
        bad.json.return_value = {"error": "nope"}
        with mock.patch.object(decision_gate.requests, "post", return_value=bad):
            self.assertEqual(g.decide("y", "b.txt"), (False, None))
        self.assertEqual(g.failures, 2)
        self.assertFalse(self.log.exists())

    def test_repeated_failures_stop_calling(self):
        g = self.gate("shadow")
        with mock.patch.object(decision_gate.requests, "post", side_effect=TimeoutError) as post:
            for n in range(6):
                self.assertEqual(g.decide(f"doc {n}", "a.txt"), (False, None))
            self.assertEqual(post.call_count, decision_gate.MAX_CONSECUTIVE_FAILURES)

    def test_no_key_fails_open_without_a_call(self):
        g = self.gate("enforce")
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": ""}), \
                mock.patch.object(decision_gate.requests, "post") as post:
            self.assertEqual(g.decide("x", "a.txt"), (False, None))
            post.assert_not_called()

    def test_text_is_scored_once_across_runs(self):
        with mock.patch.object(decision_gate.requests, "post", return_value=response(0.4)) as post:
            self.gate("shadow").decide("same text", "a.txt")
            self.gate("shadow").decide("same text", "a.txt")
            self.assertEqual(post.call_count, 1)

    def test_off_makes_no_call(self):
        with mock.patch.object(decision_gate.requests, "post") as post:
            self.assertEqual(self.gate("off").decide("x", "a.txt"), (False, None))
            post.assert_not_called()

    def test_long_text_is_sampled(self):
        text = "a" * 50000
        self.assertLess(len(decision_gate.sample(text)), decision_gate.MAX_STATE_CHARS + 100)
        self.assertEqual(decision_gate.sample("short"), "short")


if __name__ == "__main__":
    unittest.main()
