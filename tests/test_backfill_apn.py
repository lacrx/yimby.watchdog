"""backfill-apn: candidate selection, merge into the live file, polite backoff."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scrapers"))

try:
    import etrakit as e
except ImportError:  # CI installs requests; a bare checkout may not
    e = None

needs = unittest.skipIf(e is None, "requests/bs4 not installed")


@needs
class Candidates(unittest.TestCase):
    def test_skips_checked_and_known(self):
        permits = [
            {"permit_no": "A", "type": "BLD PATIO COVER"},
            {"permit_no": "B", "type": "BLD PATIO COVER", "apn": "1"},
            {"permit_no": "C", "type": "BLD PATIO COVER", "apn_checked": "2026-11-30"},
        ]
        got = [p["permit_no"] for p in e.backfill_candidates(permits, all_types=True)]
        self.assertEqual(got, ["A"])


@needs
class Merge(unittest.TestCase):
    def test_keeps_rows_written_meanwhile(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "p.jsonl"
            rows = [{"permit_no": "A", "status": "FINALED", "apn": ""},
                    {"permit_no": "NEW", "status": "RECEIVED"}]
            path.write_text("".join(json.dumps(r) + "\n" for r in rows))
            e.merge_into_file(path, {"A": {"apn": "123", "status": "", "apn_checked": "x"}})
            got = {r["permit_no"]: r for r in map(json.loads, path.read_text().splitlines())}
            self.assertEqual(got["A"]["apn"], "123")
            self.assertEqual(got["A"]["status"], "FINALED")  # blank does not overwrite
            self.assertIn("NEW", got)


@needs
class Delay(unittest.TestCase):
    def test_backs_off_and_recovers(self):
        d = e.PoliteDelay(1.5, cap=10)
        for _ in range(5):
            d.record(error=True)
        self.assertEqual(d.current, 10)
        for _ in range(20):
            d.record(0.5)
        self.assertEqual(d.current, 5)
        d.record(20)
        self.assertEqual(d.current, 10)


if __name__ == "__main__":
    unittest.main()
