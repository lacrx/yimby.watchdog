#!/usr/bin/env python3
"""download_pdf keeps a .docx as text instead of logging it as a failed download.

Del Mar posts meeting-cancellation notices as .docx. Until 2026-11-28 one of them,
the Measure Q committee's 2026-09-17 cancellation, was logged as `agency_failed`
twice a day, and it was the only finding the doctor reported. The committed
fixture `fixtures/civicplus/del-mar.json` is that exact response.

    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

try:
    import civic_utils
    from replay_failure import fixture_bytes
except ImportError:  # requests/yaml missing
    civic_utils = None

FIXTURE = REPO_ROOT / "fixtures" / "civicplus" / "del-mar.json"


@unittest.skipIf(civic_utils is None, "requests/yaml not installed")
class DocxDownload(unittest.TestCase):

    def setUp(self):
        self.docx = fixture_bytes(json.loads(FIXTURE.read_text()))
        self.tmp = tempfile.TemporaryDirectory()
        self.dest = Path(self.tmp.name) / "3922-agenda.pdf"

    def tearDown(self):
        self.tmp.cleanup()

    def _download(self, body, ctype):
        resp = mock.Mock(status_code=200, content=body, headers={"Content-Type": ctype})
        resp.raise_for_status = mock.Mock()
        with mock.patch.object(civic_utils.requests, "get", return_value=resp) as get, \
                mock.patch.object(civic_utils, "log_failure") as log, \
                mock.patch.object(civic_utils, "save_failure_fixture", return_value=None):
            ok = civic_utils.download_pdf("https://x/ViewFile/Agenda/_09172026-3922", self.dest)
        return ok, get, log

    def test_docx_is_kept_as_text_and_not_logged(self):
        ok, _, log = self._download(self.docx, "application/vnd.openxmlformats-"
                                    "officedocument.wordprocessingml.document")
        self.assertTrue(ok)
        log.assert_not_called()
        self.assertFalse(self.dest.exists(), "no .pdf may be written for a .docx")
        self.assertEqual(self.dest.with_suffix(".docx").read_bytes(), self.docx)
        self.assertIn("has been cancelled", self.dest.with_suffix(".txt").read_text())

    def test_a_saved_docx_is_not_fetched_again(self):
        self._download(self.docx, "application/msword")
        ok, get, _ = self._download(self.docx, "application/msword")
        self.assertTrue(ok)
        get.assert_not_called()

    def test_an_html_page_still_fails_and_is_logged(self):
        ok, _, log = self._download(b"<html>Access denied</html>", "text/html")
        self.assertFalse(ok)
        log.assert_called_once()
        self.assertFalse(self.dest.with_suffix(".txt").exists())

    def test_an_empty_200_is_marked_not_logged_and_not_fetched_again(self):
        ok, _, log = self._download(b"", "text/html")
        self.assertFalse(ok)
        log.assert_not_called()
        self.assertTrue(civic_utils.nofile_marker(self.dest).exists())
        ok, get, _ = self._download(b"%PDF-1.4", "application/pdf")
        self.assertFalse(ok)
        get.assert_not_called()

    def test_a_zip_that_is_not_a_docx_still_fails(self):
        import io
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("xl/workbook.xml", "<workbook/>")
        ok, _, log = self._download(buf.getvalue(), "application/zip")
        self.assertFalse(ok)
        log.assert_called_once()


if __name__ == "__main__":
    unittest.main()
