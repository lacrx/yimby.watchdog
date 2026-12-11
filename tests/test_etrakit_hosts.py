"""eTRAKiT host choice and the permit-staleness backstop.

`_connect` must use the first host that returns our newest permit unchanged, skip
one that is down or a separate copy, log a fallback, and exit nonzero when no
host qualifies. `find_stale_permits` must flag an agency with no new permit for
longer than its limit, and the finding must triage as `loss`.
"""

import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import alert_triage  # noqa: E402

try:
    import requests  # noqa: F401
    from scrapers import etrakit
except ImportError:  # CI installs requests; a bare checkout may not
    etrakit = None

REF = {"permit_no": "BLDG26-1848", "type": "RESIDENTIAL", "applied": "11/25/2026"}
CONFIG = {
    "base_url": "https://crw.example/etrakit3",
    "mirrors": [
        {"base_url": "https://origin.example/etrakit3", "tls_name": "crw.example"},
        {"base_url": "https://copy.example/eTRAKiT"},
    ],
}


@unittest.skipIf(etrakit is None, "requests/bs4 not installed")
class TestConnect(unittest.TestCase):
    def setUp(self):
        self.marker = Path(tempfile.mkdtemp()) / "permits" / ".hosts-down"
        p = mock.patch.object(etrakit, "_hosts_down_marker", return_value=self.marker)
        p.start()
        self.addCleanup(p.stop)

    def _run(self, answers):
        """answers: base_url -> what fetch_permit returns, or an exception to raise."""
        self.probed = []

        def fetch(session, base_url, permit_no, enrich=False):
            self.probed.append(base_url)
            got = answers[base_url]
            if isinstance(got, Exception):
                raise got
            return got

        with mock.patch.object(etrakit, "_reference_permit", return_value=REF), \
             mock.patch.object(etrakit, "fetch_permit", side_effect=fetch), \
             mock.patch.object(etrakit, "log_failure") as logged:
            try:
                _, url = etrakit._connect("oceanside", CONFIG)
            except SystemExit as exc:
                url = f"exit {exc.code}"
        return url, logged

    def test_primary_used_silently_when_live(self):
        url, logged = self._run({"https://crw.example/etrakit3": dict(REF)})
        self.assertEqual(url, "https://crw.example/etrakit3")
        logged.assert_not_called()

    def test_falls_back_and_logs_when_primary_is_down(self):
        url, logged = self._run({
            "https://crw.example/etrakit3": etrakit.requests.exceptions.SSLError("cert"),
            "https://origin.example/etrakit3": dict(REF),
        })
        self.assertEqual(url, "https://origin.example/etrakit3")
        self.assertEqual(logged.call_args.args[1], "etrakit host")
        self.assertIn("SSLError", logged.call_args.kwargs["error"])

    def test_separate_or_older_copy_is_never_used(self):
        url, _ = self._run({
            "https://crw.example/etrakit3": etrakit.requests.exceptions.ConnectionError("x"),
            "https://origin.example/etrakit3": etrakit.requests.exceptions.ConnectionError("x"),
            "https://copy.example/eTRAKiT": dict(REF, type="COMMERCIAL"),
        })
        self.assertEqual(url, f"exit {etrakit.EXIT_REQUEST_ERRORS}")
        self.marker.unlink()  # a fresh run, so the older copy is actually probed
        url, _ = self._run({
            "https://crw.example/etrakit3": etrakit.requests.exceptions.ConnectionError("x"),
            "https://origin.example/etrakit3": etrakit.requests.exceptions.ConnectionError("x"),
            "https://copy.example/eTRAKiT": None,
        })
        self.assertEqual(url, f"exit {etrakit.EXIT_REQUEST_ERRORS}")

    def test_copy_takes_over_once_it_is_the_live_database(self):
        url, logged = self._run({
            "https://crw.example/etrakit3": etrakit.requests.exceptions.ConnectionError("x"),
            "https://origin.example/etrakit3": etrakit.requests.exceptions.ConnectionError("x"),
            "https://copy.example/eTRAKiT": dict(REF),
        })
        self.assertEqual(url, "https://copy.example/eTRAKiT")
        self.assertEqual(logged.call_count, 1)

    def test_all_hosts_down_skips_the_probe_for_the_rest_of_the_run(self):
        down = etrakit.requests.exceptions.ConnectionError("x")
        answers = {u: down for u in ("https://crw.example/etrakit3", "https://origin.example/etrakit3",
                                     "https://copy.example/eTRAKiT")}
        self.assertEqual(self._run(answers)[0], f"exit {etrakit.EXIT_REQUEST_ERRORS}")
        self.assertTrue(self.marker.exists())
        # The next command in the run exits the same way without probing anything.
        self.assertEqual(self._run(answers)[0], f"exit {etrakit.EXIT_REQUEST_ERRORS}")
        self.assertEqual(self.probed, [])
        # Once the marker is older than the TTL, hosts are probed again, and a live one clears it.
        import os
        old = self.marker.stat().st_mtime - etrakit.HOSTS_DOWN_TTL - 1
        os.utime(self.marker, (old, old))
        self.assertEqual(self._run({"https://crw.example/etrakit3": dict(REF)})[0], "https://crw.example/etrakit3")
        self.assertFalse(self.marker.exists())

    def test_tls_name_verifies_against_the_stated_name(self):
        adapter = etrakit._make_session(tls_name="crw.example").get_adapter("https://x/")
        kw = adapter.poolmanager.connection_pool_kw
        self.assertEqual((kw["assert_hostname"], kw["server_hostname"]),
                         ("crw.example", "crw.example"))
        self.assertNotIn("cert_reqs", kw)  # chain verification left on

    def test_reference_is_highest_number_in_newest_year(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "permits"
            pdir.mkdir()
            rows = [dict(REF, permit_no="BLDG26-0999"), dict(REF), dict(REF, permit_no="X-2", type="")]
            (pdir / "etrakit-permits-2026.jsonl").write_text(
                "".join(json.dumps(r) + "\n" for r in rows))
            (pdir / "etrakit-permits-2025.jsonl").write_text(
                json.dumps(dict(REF, permit_no="BLDG25-9999")) + "\n")
            with mock.patch.object(etrakit, "agency_data_dir", return_value=Path(tmp)):
                self.assertEqual(etrakit._reference_permit("x")["permit_no"], "BLDG26-1848")


class TestStalePermits(unittest.TestCase):
    def _stale(self, permits_cfg, applied, today=date(2026, 12, 10)):
        import pipeline_doctor
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "p.jsonl"
            f.write_text("".join(json.dumps({"applied": a}) + "\n" for a in applied) + "not json\n")
            agencies = {"x": {"name": "X", "permits": dict(permits_cfg, platform="etrakit")},
                        "y": {"name": "Y"}}
            with mock.patch.object(pipeline_doctor, "load_agencies", return_value=agencies), \
                 mock.patch.object(pipeline_doctor, "permit_jsonl_files", return_value=[f]):
                return pipeline_doctor.find_stale_permits(today)

    def test_fresh_agency_passes_both_date_formats(self):
        self.assertEqual(self._stale({}, ["11/30/2026", "2026-12-01"]), [])

    def test_old_newest_permit_is_flagged(self):
        self.assertEqual(self._stale({"stale_days": 10}, ["11/25/2026"]),
                         [("x", "X", "2026-11-25", 15, None)])

    def test_future_dates_do_not_mask_staleness(self):
        self.assertEqual(len(self._stale({}, ["01/01/2026", "01/01/2099"])), 1)

    def test_known_stale_is_carried_for_a_note(self):
        self.assertEqual(self._stale({"known_stale": "dead feed"}, ["2023-12-29"])[0][4], "dead feed")

    def test_no_permits_at_all_is_flagged(self):
        self.assertEqual(self._stale({}, [])[0][2:4], ("never", None))

    def test_finding_triages_as_loss(self):
        for text in ("City of Oceanside: no new permit in 15 days; newest applied 2026-11-25 "
                     "(permit source moved, stale or blocked)",
                     "X: no new permit in any days; newest applied never (...)"):
            self.assertEqual(alert_triage.severity(text), "loss", text)


if __name__ == "__main__":
    unittest.main()
