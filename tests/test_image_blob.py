#!/usr/bin/env python3
"""A source file that is an image is marked, not logged as a failed download.

Oceanside records blob 53207 is a JPEG phone photo; it failed every run.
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

try:
    import civic_utils
except ImportError:  # requests/yaml missing
    civic_utils = None


@unittest.skipIf(civic_utils is None, "requests/yaml not installed")
class ImageBlob(unittest.TestCase):

    def test_jpeg_is_marked_not_logged_and_not_fetched_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "osr-planning-commission-20200221-r53207-staff-report.pdf"
            resp = mock.Mock(status_code=200, content=b"\xff\xd8\xff\xe1" + b"0" * 100,
                             headers={"Content-Type": "image/jpeg"})
            resp.raise_for_status = mock.Mock()
            url = "https://x/files/53207"
            with mock.patch.object(civic_utils.http, "get", return_value=resp) as get, \
                    mock.patch.object(civic_utils, "log_failure") as log, \
                    mock.patch.object(civic_utils, "save_failure_fixture") as fix:
                self.assertFalse(civic_utils.download_pdf(url, dest))
                marker = civic_utils.nofile_marker(dest)
                self.assertTrue(marker.exists())
                self.assertEqual(json.loads(marker.read_text())["reason"], "image")
                log.assert_not_called()
                fix.assert_not_called()
                self.assertFalse(civic_utils.download_pdf(url, dest))
                self.assertEqual(get.call_count, 1)

    def test_html_labelled_as_image_still_fails_loudly(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "osr-x-r1-staff-report.pdf"
            resp = mock.Mock(status_code=200, content=b"<html>Just a moment...</html>",
                             headers={"Content-Type": "image/jpeg"})
            resp.raise_for_status = mock.Mock()
            with mock.patch.object(civic_utils.http, "get", return_value=resp), \
                    mock.patch.object(civic_utils, "log_failure") as log, \
                    mock.patch.object(civic_utils, "save_failure_fixture"), \
                    mock.patch.object(civic_utils, "_try_browser_bypass", return_value=False):
                self.assertFalse(civic_utils.download_pdf("https://x/files/1", dest))
                self.assertFalse(civic_utils.nofile_marker(dest).exists())
                log.assert_called()


if __name__ == "__main__":
    unittest.main()
