"""recheck_due: nightly inside RECHECK_DAYS, weekly after watching_since, never before it."""
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import civic_utils  # noqa: E402

SUNDAY = datetime(2026, 12, 27)
MONDAY = datetime(2026, 12, 28)


class TestRecheckDue(unittest.TestCase):
    def due(self, date, now):
        cfg = {"town": {"watching_since": "2026-07-13"}}
        with mock.patch.object(civic_utils, "_agencies_cache", cfg):
            return civic_utils.recheck_due("town", date, now=now)

    def test_recent_is_nightly(self):
        self.assertTrue(self.due("2026-12-01", MONDAY))

    def test_old_after_watching_since_is_weekly(self):
        self.assertTrue(self.due("2026-07-29", SUNDAY))
        self.assertFalse(self.due("2026-07-29", MONDAY))

    def test_before_watching_since_is_never(self):
        self.assertFalse(self.due("2026-07-01", SUNDAY))

    def test_meeting_needs_recheck_reads_slug_from_docs_dir(self):
        cfg = {"town": {"watching_since": "2026-07-13"}}
        docs = Path("/nonexistent/town/documents")
        with mock.patch.object(civic_utils, "_agencies_cache", cfg), \
                mock.patch.object(civic_utils, "datetime", wraps=datetime) as dt:
            dt.now.return_value = SUNDAY
            dt.strptime = datetime.strptime
            self.assertTrue(civic_utils.meeting_needs_recheck("m1", docs, "07/29/2026"))
            dt.now.return_value = MONDAY
            self.assertFalse(civic_utils.meeting_needs_recheck("m1", docs, "07/29/2026"))


if __name__ == "__main__":
    unittest.main()
