#!/usr/bin/env python3
"""A listed file that answers 404 is marked once, not reported on every run.

sandiego.gov's Planning Commission archive links to /sites/default/files/photo_exhibits.pdf
(Oct 26 2023, PC-23-042), which the city deleted.

    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

try:
    import requests
    import civic_utils
except ImportError:  # requests/yaml missing
    civic_utils = None

URL = "https://www.sandiego.gov/sites/default/files/photo_exhibits.pdf"


@unittest.skipIf(civic_utils is None, "requests/yaml not installed")
class DeadLink(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dest = Path(self.tmp.name) / "photo_exhibits.pdf"

    def tearDown(self):
        self.tmp.cleanup()

    def _download(self, **kw):
        resp = mock.Mock(status_code=404, content=b"", headers={})
        resp.raise_for_status = mock.Mock(side_effect=requests.HTTPError("404", response=resp))
        with mock.patch.object(civic_utils.http, "get", return_value=resp) as get, \
                mock.patch.object(civic_utils, "log_failure") as log, \
                mock.patch.object(civic_utils, "save_failure_fixture", return_value=None):
            ok = civic_utils.download_pdf(URL, self.dest, **kw)
        return ok, get, log

    def test_dead_link_is_marked_not_logged_and_not_fetched_again(self):
        ok, _, log = self._download(dead_link_ok=True)
        self.assertFalse(ok)
        log.assert_not_called()
        marker = civic_utils.nofile_marker(self.dest)
        self.assertTrue(marker.exists())
        self.assertIn('"status": 404', marker.read_text())
        ok, get, _ = self._download(dead_link_ok=True)
        self.assertFalse(ok)
        get.assert_not_called()

    def test_404_is_still_logged_by_default(self):
        ok, _, log = self._download()
        self.assertFalse(ok)
        log.assert_called_once()
        self.assertFalse(civic_utils.nofile_marker(self.dest).exists())


if __name__ == "__main__":
    unittest.main()
