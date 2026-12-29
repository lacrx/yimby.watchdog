"""oceanside.old_meeting_due: an old meeting returns only for a missing file, on the weekly day."""
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scrapers"))

import oceanside  # noqa: E402

OLD = datetime(2026, 7, 1)


class TestOldMeetingDue(unittest.TestCase):
    def test_all_files_held_is_never_due(self):
        with mock.patch.object(oceanside, "recheck_due", return_value=True):
            self.assertFalse(oceanside.old_meeting_due(OLD, True))

    def test_missing_file_is_due_only_when_recheck_due(self):
        with mock.patch.object(oceanside, "recheck_due", return_value=True) as due:
            self.assertTrue(oceanside.old_meeting_due(OLD, False))
            due.assert_called_once_with("oceanside", "2026-07-01")
        with mock.patch.object(oceanside, "recheck_due", return_value=False):
            self.assertFalse(oceanside.old_meeting_due(OLD, False))


if __name__ == "__main__":
    unittest.main()
