#!/usr/bin/env python3
"""A 404 on a listed file is remembered, not logged, when the caller opts in.

The San Diego Planning Commission Reports archive links a deleted
photo_exhibits.pdf that answers 404; it was logged and refetched every run.

    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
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
class DeadLinkMarker(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dest = Path(self.tmp.name) / "1-reports-photo_exhibits.pdf"
        civic_utils._dead_links.clear()

    def tearDown(self):
        self.tmp.cleanup()

    def _download(self, **kw):
        resp = mock.Mock(status_code=404, content=b"<html>Page not found</html>",
                         headers={"Content-Type": "text/html"})
        resp.raise_for_status = mock.Mock(side_effect=requests.HTTPError(response=resp))
        with mock.patch.object(civic_utils.http, "get", return_value=resp) as get, \
                mock.patch.object(civic_utils, "log_failure") as log, \
                mock.patch.object(civic_utils, "save_failure_fixture", return_value=None):
            ok = civic_utils.download_pdf(URL, self.dest, **kw)
        return ok, get, log

    def test_404_is_marked_not_logged_and_not_fetched_again(self):
        ok, _, log = self._download(dead_link_ok=True)
        self.assertFalse(ok)
        log.assert_not_called()
        marker = civic_utils.nofile_marker(self.dest)
        self.assertEqual(json.loads(marker.read_text())["status"], 404)
        ok, get, _ = self._download(dead_link_ok=True)
        self.assertFalse(ok)
        get.assert_not_called()

    def test_404_is_still_logged_by_default(self):
        ok, _, log = self._download()
        self.assertFalse(ok)
        log.assert_called_once()
        self.assertFalse(civic_utils.nofile_marker(self.dest).exists())

    def test_an_old_404_marker_is_rechecked(self):
        self._download(dead_link_ok=True)
        marker = civic_utils.nofile_marker(self.dest)
        data = json.loads(marker.read_text())
        data["at"] = (datetime.now().astimezone() - timedelta(days=91)).isoformat(timespec="seconds")
        marker.write_text(json.dumps(data))
        _, get, _ = self._download(dead_link_ok=True)
        get.assert_called_once()

    def test_a_naive_marker_timestamp_does_not_raise(self):
        self._download(dead_link_ok=True)
        marker = civic_utils.nofile_marker(self.dest)
        data = json.loads(marker.read_text())
        data["at"] = (datetime.now() - timedelta(days=91)).isoformat(timespec="seconds")
        marker.write_text(json.dumps(data))
        _, get, _ = self._download(dead_link_ok=True)
        get.assert_called_once()

    def test_many_dead_links_on_one_host_are_logged_as_a_site_move(self):
        logged = 0
        for i in range(civic_utils.DEAD_LINK_MAX_PER_RUN + 2):
            self.dest = Path(self.tmp.name) / f"{i}-reports-x.pdf"
            _, _, log = self._download(dead_link_ok=True)
            logged += log.call_count
        self.assertEqual(logged, 2)
        self.assertFalse(civic_utils.nofile_marker(self.dest).exists())


if __name__ == "__main__":
    unittest.main()
