"""coverage_gaps counts only meetings dated on or after the agency's watching_since."""
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import civic_utils  # noqa: E402
import coverage_gaps  # noqa: E402


class TestCoverageGaps(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "docs").mkdir()
        for mid, date in (("town-cc-20250105", "01/05/2025"),   # before: backfill
                          ("town-cc-20260801", "08/01/2026"),   # after, empty: loss
                          ("town-cc-20260901", "09/01/2026")):  # after, held
            d = self.tmp / "meetings" / mid
            d.mkdir(parents=True)
            (d / "meeting.json").write_text(json.dumps(
                {"body": "City Council", "date": date, "agenda_url": "http://x/a.pdf"}))
        (self.tmp / "docs" / "town-cc-20260901-agenda.txt").write_text("text")

    def run_gaps(self, since):
        cfg = {"town": {"bodies": ["City Council"], "watching_since": since}}
        with mock.patch.object(civic_utils, "_agencies_cache", cfg), \
                mock.patch.object(coverage_gaps, "agency_meetings_dir",
                                  return_value=self.tmp / "meetings"), \
                mock.patch.object(coverage_gaps, "agency_docs_dir",
                                  return_value=self.tmp / "docs"):
            return coverage_gaps.gaps("town", cfg["town"], datetime(2026, 12, 29))

    def test_before_watching_since_is_not_a_gap(self):
        since, counted, rows = self.run_gaps("2026-07-13")
        self.assertEqual(since, "2026-07-13")
        self.assertEqual(counted, 2)
        self.assertEqual([r[2] for r in rows], ["town-cc-20260801"])

    def test_no_watching_since_reports_nothing(self):
        self.assertEqual(self.run_gaps(None), (None, 0, []))


if __name__ == "__main__":
    unittest.main()
