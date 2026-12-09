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
    def _run(self, answers):
        """answers: base_url -> what fetch_permit returns, or an exception to raise."""
        def fetch(session, base_url, permit_no, enrich=False):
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

    def _probe_with(self, hosts_permits):
        ref = dict(REF, others=[dict(REF, permit_no="BLDG26-1847"),
                                dict(REF, permit_no="BLDG26-1846")])

        def fetch(session, base_url, permit_no, enrich=False):
            return hosts_permits.get(permit_no)

        with mock.patch.object(etrakit, "fetch_permit", side_effect=fetch):
            return etrakit._probe(None, "https://h", ref)

    def test_edited_newest_permit_does_not_reject_live_host(self):
        self.assertIsNone(self._probe_with({
            "BLDG26-1848": dict(REF, type="PME", applied="12/7/2026"),
            "BLDG26-1847": dict(REF, permit_no="BLDG26-1847"),
        }))

    def test_host_disagreeing_on_every_reference_is_rejected(self):
        self.assertIsNotNone(self._probe_with({
            "BLDG26-1848": dict(REF, type="PME"),
            "BLDG26-1847": dict(REF, type="OTHER"),
            "BLDG26-1846": None,
        }))

    def test_reference_carries_older_permits(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "permits"
            pdir.mkdir()
            rows = [dict(REF, permit_no=f"BLDG26-{n:04d}") for n in range(1840, 1849)]
            (pdir / "etrakit-permits-2026.jsonl").write_text(
                "".join(json.dumps(r) + "\n" for r in rows))
            with mock.patch.object(etrakit, "agency_data_dir", return_value=Path(tmp)):
                ref = etrakit._reference_permit("x")
        self.assertEqual(ref["permit_no"], "BLDG26-1848")
        self.assertEqual(ref["others"][0]["permit_no"], "BLDG26-1847")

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
