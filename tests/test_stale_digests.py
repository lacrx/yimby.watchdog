#!/usr/bin/env python3
"""The doctor's stale-digest check names months whose digest lags its inputs.

Seen 2026-12: the rollup logged "done" nightly while 2026-11 sat three weeks
stale. stale_months() is what the doctor reports; it must also write nothing,
because the doctor calls it from --dry-run.

    python3 -m unittest discover -s tests -v
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from transforms import monthly_rollup as mr  # noqa: E402

MEETING = {"meeting_id": "m1", "date": "2026-11-04", "body": "City Council",
           "agency": "City of Oceanside", "votes": [], "housing_items": []}


class StaleMonths(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()) / "monthly"
        empty = lambda: {}  # noqa: E731
        patches = [mock.patch.object(mr, "MONTHLY_DIR", self.dir),
                   mock.patch.object(mr, "load_meetings_by_month", lambda: {"2026-11": [MEETING]}),
                   mock.patch.object(mr, "load_projects", lambda: ({}, None))]
        for name in ("load_permits_by_month", "load_permits_approved_by_month",
                     "load_permits_issued_by_month", "load_planning_by_month",
                     "load_intel_by_month"):
            patches.append(mock.patch.object(mr, name, empty))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_missing_digest_reported_and_nothing_written(self):
        self.assertEqual(mr.stale_months(), [("2026-11", "missing")])
        self.assertFalse(self.dir.exists())

    def test_changed_then_current(self):
        self.dir.mkdir(parents=True)
        out = self.dir / "2026-11.json"
        out.write_text(json.dumps({"_source_hash": "old"}))
        self.assertEqual(mr.stale_months(), [("2026-11", "changed")])
        digest = mr.merge_month("2026-11", [MEETING], [], [], {}, [], [], [])
        out.write_text(json.dumps({"_source_hash": digest["_source_hash"]}))
        self.assertEqual(mr.stale_months(), [])


if __name__ == "__main__":
    unittest.main()
