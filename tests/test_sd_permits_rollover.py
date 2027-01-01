"""sd_permits: the new year's file is missing right after the year rolls over."""
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scrapers"))
sys.path.insert(0, str(ROOT))
import sd_permits

BASE = "https://example.test/development_permits"
CSV = ("APPROVAL_ID,APPROVAL_TYPE,APPROVAL_CREATE_DATE\n"
       "A1,Building Permit,2026-12-30\n").encode()


def _resp(status, content=b""):
    r = requests.Response()
    r.status_code = status
    r._content = content
    r.url = BASE
    return r


def _today(y, m, d):
    class FakeDate(date):
        @classmethod
        def today(cls):
            return cls(y, m, d)
    return FakeDate


class RolloverTest(unittest.TestCase):
    def _fetch(self, today, statuses, year=2027):
        def get(url, **kw):
            y = int(url.split("approvals_created_")[1][:4])
            s = statuses[y]
            return _resp(s, CSV if s == 200 else b"")
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(sd_permits, "load_agencies",
                                  return_value={"san_diego": {"permits": {"base_url": BASE}}}), \
                mock.patch.object(sd_permits, "agency_data_dir", return_value=Path(tmp)), \
                mock.patch.object(sd_permits, "date", _today(*today)), \
                mock.patch.object(sd_permits.http, "get", side_effect=get):
            try:
                return sd_permits.fetch("san_diego", year), list(Path(tmp).rglob("*.jsonl"))
            except requests.HTTPError:
                raise

    def test_new_year_missing_is_skipped(self):
        n, files = self._fetch((2027, 1, 1), {2027: 403, 2026: 200})
        self.assertEqual(n, 0)
        self.assertEqual(files, [])

    def test_both_years_blocked_still_raises(self):
        with self.assertRaises(requests.HTTPError):
            self._fetch((2027, 1, 1), {2027: 403, 2026: 403})

    def test_missing_file_late_in_year_still_raises(self):
        with self.assertRaises(requests.HTTPError):
            self._fetch((2027, 6, 1), {2027: 403, 2026: 200})


if __name__ == "__main__":
    unittest.main()
