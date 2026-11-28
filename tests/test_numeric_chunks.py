#!/usr/bin/env python3
"""Chunks that are tables of numbers are retired instead of sent to claude -p.

Measured 2026-11-28: traffic count printouts in Carlsbad Traffic and Mobility
packets took 40% of extraction calls and yielded nothing. These tests pin the
threshold's two sides and check a skipped chunk is recorded, not silently lost.

    python3 -m unittest discover -s tests -v
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from transforms import triage  # noqa: E402

COUNT_ROWS = ("  04:45      0    3      2     7       2       10     16:45   104    448\n"
              "  05:00      4           4             8              17:00    95     59\n") * 500
PROSE = ("Motion by Council Member Acosta, second by Bhat-Patel, to approve the "
         "density bonus for 50 units at 2885 Roosevelt Street. Approved 4-1.\n") * 300


class NumericRatio(unittest.TestCase):
    def test_count_table_is_numeric(self):
        self.assertTrue(triage.is_numeric_chunk(COUNT_ROWS))

    def test_prose_with_numbers_is_not(self):
        self.assertFalse(triage.is_numeric_chunk(PROSE))

    def test_budget_line_items_stay_below_threshold(self):
        budget = "Contract with Kimley-Horn for traffic signal design $1,250,000.00\n" * 400
        self.assertFalse(triage.is_numeric_chunk(budget))

    def test_empty_text(self):
        self.assertEqual(triage.numeric_ratio("   \n"), 0.0)


class SkipInExtraction(unittest.TestCase):
    def test_numeric_chunk_is_retired_and_counted(self):
        # extract_structured reads config at import; CI has neither
        # config.local.yaml nor AWS, so serve every key its default.
        import config
        with mock.patch.object(config, "_load", return_value={}):
            from transforms import extract_structured as es
        text = PROSE[:es.CHUNK_SIZE - 5000] + "\n" + COUNT_ROWS[:es.CHUNK_SIZE * 2]
        calls = []

        def fake_call(prompt, schema=None):
            calls.append(prompt)
            return {"meeting_id": "m", "votes": [{"item": "x"}]}, None

        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(es, "_call_claude", side_effect=fake_call), \
                mock.patch.object(es.time, "sleep"):
            record, err = es.extract_structured(text, {}, cache_path=Path(d) / "x.chunks")

        n_chunks = len(es._split_chunks(text))
        self.assertIsNone(err)
        self.assertGreater(record["_retired_chunks"], 0)
        self.assertEqual(len(calls) + record["_retired_chunks"], n_chunks)
        self.assertNotIn("_partial", record)


if __name__ == "__main__":
    unittest.main()
