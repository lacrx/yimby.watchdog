"""A broken file the source serves is logged once a fortnight, not every night (#98).

North Park's 2025-04-15 minutes are 128 bytes of MacBinary header served as application/pdf.
"""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    import civic_utils
except ImportError:  # requests/yaml missing
    civic_utils = None

MACBIN = b"\x00\x1bNPPC Minutes 04-15-2025.pdf" + b"\x00" * 60 + b"mBIN" + b"\x00" * 36


@unittest.skipIf(civic_utils is None, "requests/yaml not installed")
class BadBody(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dest = Path(self.tmp.name) / "cpg-north-park-20250415-minutes-x.pdf"

    def _download(self, body, ctype="application/pdf"):
        resp = mock.Mock(status_code=200, content=body, headers={"Content-Type": ctype}, text="")
        resp.raise_for_status = mock.Mock()
        with mock.patch.object(civic_utils.http, "get", return_value=resp) as get, \
                mock.patch.object(civic_utils, "log_failure") as log, \
                mock.patch.object(civic_utils, "save_failure_fixture", return_value=None), \
                mock.patch.object(civic_utils, "_try_browser_bypass", return_value=False):
            ok = civic_utils.download_pdf("https://www.sandiego.gov/x.pdf", self.dest)
        return ok, get, log

    def test_broken_file_is_logged_once_then_skipped(self):
        ok, _, log = self._download(MACBIN)
        self.assertFalse(ok)
        log.assert_called_once()
        marker = civic_utils.nofile_marker(self.dest)
        self.assertEqual(json.loads(marker.read_text())["reason"], "bad-body")
        _, get, log = self._download(MACBIN)
        get.assert_not_called()
        log.assert_not_called()

    def test_marker_expires_after_a_fortnight(self):
        self._download(MACBIN)
        marker = civic_utils.nofile_marker(self.dest)
        data = json.loads(marker.read_text())
        data["at"] = (datetime.now() - timedelta(days=civic_utils.BAD_BODY_RECHECK_DAYS)).isoformat()
        marker.write_text(json.dumps(data))
        _, get, log = self._download(b"%PDF-1.4 fixed")
        get.assert_called_once()
        self.assertTrue(self.dest.exists())
        self.assertFalse(marker.exists())

    def test_an_html_page_keeps_failing_loudly(self):
        for body, ctype in ((b"<html>Just a moment...</html>", "application/pdf"),
                            (b"Access denied", "text/html")):
            civic_utils.nofile_marker(self.dest).unlink(missing_ok=True)
            self._download(body, ctype)
            _, get, log = self._download(body, ctype)
            get.assert_called_once()
            log.assert_called_once()


if __name__ == "__main__":
    unittest.main()
