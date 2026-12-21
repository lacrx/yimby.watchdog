import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scrapers"))
import carlsbad  # noqa: E402


class FolderDates(unittest.TestCase):
    def test_cms_title_forms(self):
        for title, want in [
                ("Dec. 8. 2026, 5 p.m. City Council Chamber - Regular Meeting", datetime(2026, 12, 8)),
                ("Nov. 17, 2026, 5 p.m. City Council Chamber", datetime(2026, 11, 17)),
                ("Sept. 1, 2026, 5 p.m.", datetime(2026, 9, 1)),
                ("March 10, 2026 Regular Meeting", datetime(2026, 3, 10)),
                ("03-10-2026 Regular Meeting", datetime(2026, 3, 10))]:
            self.assertEqual(carlsbad.parse_date(title), want, title)
