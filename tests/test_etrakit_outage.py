#!/usr/bin/env python3
"""The eTRAKiT outage of 2026-11-24: a wrong-name certificate, and a scraper that called it done.

An eTRAKiT phase that stops short exits nonzero, so `log_phase_error` sends it to GlitchTip
and the next outage is filed there. Host choice and the certificate-name check that
replaced the 2026-11-27 fingerprint pin are in test_etrakit_hosts.py.

    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

try:
    import requests  # noqa: F401
    from scrapers import etrakit
except ImportError:  # CI installs requests; a bare checkout may not
    etrakit = None


@unittest.skipIf(etrakit is None, "requests/bs4 not installed")
class TestPersistentFailures(unittest.TestCase):
    """A partial failure exits nonzero only when the same item keeps failing."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        log = Path(self.tmp.name) / "errors.jsonl"
        patcher = mock.patch.object(etrakit.civic_utils, "ERRORS_LOG", log)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def _fail_in_runs(self, n, item="BLDG26-0302", phase="enrich"):
        failed = []
        for i in range(n):
            with mock.patch.dict(etrakit.os.environ, {"WATCHDOG_RUN_ID": f"run-{i}"}):
                failed = []
                etrakit._request_error("oceanside", phase, item, TimeoutError("read"), failed)
        return failed

    def test_two_runs_is_routine(self):
        failed = self._fail_in_runs(2)
        self.assertEqual(etrakit.persistent_failures("oceanside", "enrich", failed), [])
        etrakit._finish("oceanside", "enrich", failed)  # returns, no exit

    def test_three_runs_exits_nonzero(self):
        failed = self._fail_in_runs(3)
        self.assertEqual(etrakit.persistent_failures("oceanside", "enrich", failed),
                         ["BLDG26-0302"])
        with self.assertRaises(SystemExit) as cm:
            etrakit._finish("oceanside", "enrich", failed)
        self.assertEqual(cm.exception.code, etrakit.EXIT_REQUEST_ERRORS)

    def test_same_run_counts_once(self):
        with mock.patch.dict(etrakit.os.environ, {"WATCHDOG_RUN_ID": "one"}):
            failed = []
            for _ in range(5):
                etrakit._request_error("oceanside", "enrich", "BLDG26-0302",
                                       TimeoutError("read"), failed)
        self.assertEqual(etrakit.persistent_failures("oceanside", "enrich", failed), [])

    def test_other_phase_and_old_records_do_not_count(self):
        self._fail_in_runs(3, phase="refresh")
        self.assertEqual(etrakit.persistent_failures(
            "oceanside", "enrich", ["BLDG26-0302"]), [])
        later = etrakit.datetime.now() + etrakit.timedelta(days=etrakit.PERSIST_DAYS)
        self.assertEqual(etrakit.persistent_failures(
            "oceanside", "refresh", ["BLDG26-0302"], now=later), [])

    def test_an_item_that_recovered_is_not_reported(self):
        self._fail_in_runs(3)
        # This run it succeeded, so it is not in this run's failed list.
        self.assertEqual(etrakit.persistent_failures("oceanside", "enrich", []), [])

    def test_outage_still_exits_with_no_history(self):
        with self.assertRaises(SystemExit):
            etrakit._finish("oceanside", "permits", [], outage="scan stopped")


@unittest.skipIf(etrakit is None, "requests/bs4 not installed")
class TestMissOrError(unittest.TestCase):
    """Only eTRAKiT's own not-found page is a miss; any other empty answer is an error."""

    # Recorded from Oceanside on 2026-11-27 for BLDG26-1855. Kept beside this file:
    # .gitignore's `data/` would hide a tests/data/ directory.
    NOT_FOUND = (Path(__file__).parent / "etrakit-permit-not-found.html").read_text()
    PERMIT = ('<span id="ctl00_cplMain_lblPermitType">BLD ACCESSORY DWELLING</span>'
              '<span id="ctl00_cplMain_lblPermitStatus">RECEIVED</span>')

    def _fetch(self, status, body):
        session = mock.Mock()
        session.get.return_value = mock.Mock(status_code=status, text=body)
        return etrakit.fetch_permit(session, "https://x/etrakit3", "BLDG26-1849")

    def test_recorded_not_found_page_is_a_miss(self):
        self.assertIsNone(self._fetch(500, self.NOT_FOUND))

    def test_a_permit_page_parses(self):
        p = self._fetch(200, self.PERMIT)
        self.assertEqual((p["type"], p["status"]), ("BLD ACCESSORY DWELLING", "RECEIVED"))

    def test_a_different_500_is_an_error(self):
        with self.assertRaises(etrakit.PermitPageError):
            self._fetch(500, "<h1>Service Unavailable</h1>")

    def test_a_200_with_no_permit_is_an_error(self):
        # A maintenance or login page answering 200 used to count as a miss, and
        # fifty of those in a row read as "no new permits".
        with self.assertRaises(etrakit.PermitPageError):
            self._fetch(200, "<html><title>Scheduled maintenance</title></html>")

    def test_the_marker_on_a_200_is_not_a_miss(self):
        with self.assertRaises(etrakit.PermitPageError):
            self._fetch(200, "<p>Search_Permit.PermitDetails</p>")


if __name__ == "__main__":
    unittest.main()
