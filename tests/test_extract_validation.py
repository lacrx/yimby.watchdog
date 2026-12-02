#!/usr/bin/env python3
"""An extraction record keeps only the keys the schema and pipeline define.

Seen 2026-11: the model sometimes echoes junk top-level keys ("hhh", "prompt",
"input", "structured_output"). They pass the votes check and sit in the data.

    python3 -m unittest discover -s tests -v
"""

import json
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

# extract_structured reads config at import; CI has neither config.local.yaml
# nor AWS, so serve every key its default.
import config  # noqa: E402

with mock.patch.object(config, "_load", return_value={}):
    from transforms import extract_structured as es  # noqa: E402
_normalize_record = es._normalize_record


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


class Clean(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / "bad.json").write_text(json.dumps({"votes": [1], "hhh": "1"}))
        (self.dir / "good.json").write_text(json.dumps({"votes": [], "notes": "n"}))
        (self.dir / "state.json").write_text(json.dumps({"hhh": 1}))  # not a record
        p = mock.patch.object(es, "STRUCTURED_DIR", self.dir)
        p.start()
        self.addCleanup(p.stop)

    def read(self, name):
        return json.loads((self.dir / name).read_text())

    def test_dry_run_writes_nothing(self):
        es.cmd_clean(Namespace(dry_run=True))
        self.assertIn("hhh", self.read("bad.json"))

    def test_clean_rewrites_only_records_with_stray_keys(self):
        es.cmd_clean(Namespace(dry_run=False))
        self.assertEqual(self.read("bad.json"), {"votes": [1]})
        self.assertEqual(self.read("good.json"), {"votes": [], "notes": "n"})
        self.assertEqual(self.read("state.json"), {"hhh": 1})


if __name__ == "__main__":
    unittest.main()
