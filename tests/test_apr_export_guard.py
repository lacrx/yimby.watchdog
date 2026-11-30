"""The APR export refuses records that hcd_apr.py enrich never tagged.

A bare `hcd_apr.py download` once left every row of apr_filings.parquet
non-downtown for a month. build_apr_table must return None for such a file so
the last good Parquet stays in S3, and must still build an enriched one.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "transforms"))

import export_parquet  # noqa: E402

BARE = {"year": "2025", "apn": "1470101100", "tot_proposed_units": 4}


class AprExportGuard(unittest.TestCase):
    def build(self, records):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "hcd-apr-oceanside.json"
            path.write_text(json.dumps(records))
            with mock.patch.object(export_parquet, "APR_FILE", path):
                return export_parquet.build_apr_table()

    def test_unenriched_file_is_refused(self):
        self.assertIsNone(self.build([BARE, dict(BARE, apn="1470101200")]))

    def test_enriched_file_builds(self):
        rows = [dict(BARE, zones=["D-C"], is_downtown=True),
                dict(BARE, apn="1470101200", zones=["RS"], is_downtown=False)]
        cols = self.build(rows)
        self.assertEqual(cols["is_downtown"], [True, False])
        self.assertEqual(cols["zones"], ["D-C", "RS"])


if __name__ == "__main__":
    unittest.main()
