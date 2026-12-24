"""download_pdf treats an image served as a document as "no file", not a failure."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import civic_utils  # noqa: E402

URL = "https://records.ci.oceanside.ca.us/civica/filebank/blobdload.asp?blobid=53207"


class DownloadImageTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        d = Path(self._tmp.name) / "data/oceanside/documents"
        d.mkdir(parents=True)
        self.dest = d / "osr-x-r53207-staff-report.pdf"

    def test_jpeg_is_marked_nofile_and_not_logged(self):
        resp = mock.Mock(status_code=200, headers={"Content-Type": "image/jpeg"},
                         content=b"\xff\xd8\xff\xe1" + b"0" * 2000)
        resp.raise_for_status = lambda: None
        with mock.patch.object(civic_utils.http, "get", return_value=resp) as get, \
                mock.patch.object(civic_utils, "log_failure") as log, \
                mock.patch.object(civic_utils, "save_failure_fixture"):
            self.assertFalse(civic_utils.download_pdf(URL, self.dest))
            log.assert_not_called()
            marker = civic_utils.nofile_marker(self.dest)
            self.assertTrue(marker.exists())
            self.assertEqual(json.loads(marker.read_text())["url"], URL)
            get.reset_mock()
            self.assertFalse(civic_utils.download_pdf(URL, self.dest))
            get.assert_not_called()


if __name__ == "__main__":
    unittest.main()
