import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scrapers"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import civicplus


class YearWindows(unittest.TestCase):
    def test_seven_years_cover_the_range_without_gaps(self):
        start, end = datetime(2020, 1, 1), datetime(2026, 12, 21)
        w = civicplus.year_windows(start, end)
        self.assertEqual(w[0][1], end)
        self.assertEqual(w[-1][0], start)
        for (s, _), (_, e) in zip(w, w[1:]):
            self.assertEqual((s - e).days, 1)
        self.assertTrue(all((e - s).days <= 365 for s, e in w))

    def test_short_range_is_one_window(self):
        s, e = datetime(2026, 10, 1), datetime(2026, 12, 21)
        self.assertEqual(civicplus.year_windows(s, e), [(s, e)])


if __name__ == "__main__":
    unittest.main()
