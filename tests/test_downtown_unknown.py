"""An unplaced permit or filing exports is_downtown as null, not False.

Most 2020-24 permits have no APN and 754 cached APNs are unknown to the city
GIS. Publishing False for those read as "not downtown" when nothing was known.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "transforms"))

import export_parquet  # noqa: E402


class DowntownOrNull(unittest.TestCase):
    def test_values(self):
        f = export_parquet.downtown_or_null
        self.assertIs(f({"is_downtown": True}), True)
        self.assertIs(f({"is_downtown": False}), False)
        self.assertIsNone(f({"is_downtown": None}))
        self.assertIsNone(f({}))  # never enriched


if __name__ == "__main__":
    unittest.main()
