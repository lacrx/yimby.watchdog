#!/usr/bin/env python3
"""An extraction record keeps only the keys the schema and pipeline define.

Seen 2026-11: the model sometimes echoes junk top-level keys ("hhh", "prompt",
"input", "structured_output"). They pass the votes check and sit in the data.

    python3 -m unittest discover -s tests -v
"""

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from transforms.extract_structured import _normalize_record  # noqa: E402


class StrayKeys(unittest.TestCase):
    def test_junk_keys_dropped_and_known_kept(self):
        raw = {"votes": [], "housing_items": [], "hhh": "1", "prompt": "{}",
               "_source": "a.txt", "votes_note": "none recorded",
               "advocacy_score": 1}
        rec = _normalize_record(raw)
        self.assertNotIn("hhh", rec)
        self.assertNotIn("prompt", rec)
        for k in ("votes", "housing_items", "_source", "votes_note", "advocacy_score"):
            self.assertIn(k, rec)

    def test_record_without_votes_rejected(self):
        self.assertIsNone(_normalize_record({"hhh": "1"}))


if __name__ == "__main__":
    unittest.main()
