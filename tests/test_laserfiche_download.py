"""A challenged Laserfiche download goes to the browser bypass, and a failure is logged.

Since about 2026-11-14 portal.laserfiche.com answers ElectronicFile.aspx with a Cloudflare
challenge. The scraper printed "Failed:" and moved on, so Vista and Poway lost every new
document for weeks with nothing in errors.jsonl or GlitchTip.
"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scrapers"))
import laserfiche as lf


def response(status, body, headers=None):
    r = mock.Mock(status_code=status, content=body, headers=headers or {})
    return r


class DownloadTest(unittest.TestCase):
    def setUp(self):
        self.client = lf.LaserficheClient.__new__(lf.LaserficheClient)
        self.client.repo = "r-test"
        self.client.session = mock.Mock()
        self.client._last = 0.0
        self.client.requests = 0
        self.dest = Path(tempfile.mkdtemp()) / "doc.pdf"
        for target, value in (("_cf_dead_domains", set()), ("DATA_DIR", self.dest.parent)):
            patcher = mock.patch.object(lf.civic_utils, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_download(self, resp, bypass_ok):
        self.client.session.request.return_value = resp
        with mock.patch.object(lf.civic_utils, "_try_browser_bypass", return_value=bypass_ok) as bypass, \
                mock.patch.object(lf.civic_utils, "log_failure") as logged:
            ok = self.client.download_pdf(7, self.dest)
        return ok, bypass, logged

    def test_plain_pdf_needs_no_bypass(self):
        ok, bypass, logged = self.run_download(response(200, b"%PDF-1.6 x"), False)
        self.assertTrue(ok)
        bypass.assert_not_called()
        logged.assert_not_called()
        self.assertTrue(self.dest.read_bytes().startswith(b"%PDF"))

    def test_challenge_uses_the_bypass(self):
        ok, bypass, logged = self.run_download(
            response(403, b"<html>Just a moment", {"cf-mitigated": "challenge"}), True)
        self.assertTrue(ok)
        self.assertEqual(bypass.call_args.args[1], self.dest)
        self.assertTrue(bypass.call_args.kwargs["direct"])  # no cookie tiers: 4 fewer challenged GETs
        logged.assert_not_called()

    def test_a_429_stops_the_run_instead_of_trying_the_bypass(self):
        self.client.session.request.return_value = response(
            429, b"<html><title>Just a moment...</title>", {"cf-mitigated": "challenge"})
        self.client.session.request.return_value.url = "https://x/"
        with mock.patch.object(lf.civic_utils, "_try_browser_bypass") as bypass:
            with self.assertRaises(lf.PortalBlocked):
                self.client.download_pdf(7, self.dest)
        bypass.assert_not_called()
        self.assertGreater(lf.blocked_until(), 0)

    def test_bare_403_or_503_is_treated_as_a_challenge(self):
        for status in (403, 503):
            ok, bypass, _ = self.run_download(response(status, b"<html>"), True)
            self.assertTrue(ok, status)
            bypass.assert_called_once()

    def test_a_network_error_is_logged_not_raised(self):
        self.client.session.request.side_effect = ConnectionError("reset")
        with mock.patch.object(lf.civic_utils, "_try_browser_bypass") as bypass, \
                mock.patch.object(lf.civic_utils, "log_failure") as logged:
            ok = self.client.download_pdf(7, self.dest)
        self.assertFalse(ok)
        bypass.assert_not_called()
        self.assertEqual(logged.call_args.kwargs["status"], "ConnectionError")

    def test_a_failed_bypass_is_logged(self):
        ok, _, logged = self.run_download(
            response(403, b"<html>Just a moment", {"cf-mitigated": "challenge"}), False)
        self.assertFalse(ok)
        self.assertEqual(logged.call_args.args[1], "laserfiche download")
        self.assertEqual(logged.call_args.kwargs["platform"], "laserfiche")

    def test_a_non_pdf_without_challenge_is_logged_not_bypassed(self):
        ok, bypass, logged = self.run_download(response(200, b"<html>not found"), True)
        self.assertFalse(ok)
        bypass.assert_not_called()
        self.assertEqual(logged.call_args.kwargs["msg"], "no PDF")


    def test_no_request_once_the_bypass_gave_up_on_the_host(self):
        lf.civic_utils._cf_dead_domains.add("portal.laserfiche.com")
        ok = self.client.download_pdf(7, self.dest)
        self.assertFalse(ok)
        self.client.session.request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
