"""_try_browser_bypass(direct=True) goes straight to the browser, with no cookie GETs.

On portal.laserfiche.com cookies never clear the download challenge, so the cookie tiers
cost four challenged requests per document before the browser fetch that works.
"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import civic_utils
from lib.cf_bypass import BrowserBusy

URL = "https://portal.laserfiche.com/Portal/ElectronicFile.aspx?docid=1&repo=r"


class DirectTest(unittest.TestCase):
    def setUp(self):
        self.dest = Path(tempfile.mkdtemp()) / "doc.pdf"
        self.session = mock.Mock(user_agent="ua")
        for target, value in (("_cf_session", self.session), ("_cf_cookies", {"portal.laserfiche.com": {"c": "1"}}),
                              ("_cf_dead_domains", set()), ("_cf_fail_counts", {}),
                              ("_cf_busy_until", 0.0), ("_cf_bypass_dead", False)):
            p = mock.patch.object(civic_utils, target, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(civic_utils.http, "get")
        self.get = p.start()
        self.addCleanup(p.stop)

    def test_pdf_from_the_browser_with_no_cookie_request(self):
        def download(url, dest):
            dest.write_bytes(b"%PDF-1.7 x")
            return b"%PDF-1.7 x"
        self.session.download.side_effect = download
        self.assertTrue(civic_utils._try_browser_bypass(URL, self.dest, direct=True))
        self.get.assert_not_called()
        self.session.get_request_cookies.assert_not_called()

    def test_non_pdf_counts_one_failure(self):
        self.session.download.return_value = b"<html>"
        self.assertFalse(civic_utils._try_browser_bypass(URL, self.dest, direct=True))
        self.assertEqual(civic_utils._cf_fail_counts["portal.laserfiche.com"], 1)
        self.get.assert_not_called()

    def test_busy_browser_holds_off(self):
        self.session.download.side_effect = BrowserBusy("held")
        self.assertFalse(civic_utils._try_browser_bypass(URL, self.dest, direct=True))
        self.assertGreater(civic_utils._cf_busy_until, 0)


if __name__ == "__main__":
    unittest.main()
