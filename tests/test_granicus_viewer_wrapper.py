"""A Granicus MetaViewer wrapper page is followed once to the document in its iframe."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import civic_utils

WRAPPER = (ROOT / "tests/fixtures/live/gh-70-0.html").read_bytes()
URL = "https://encinitas.granicus.com/MetaViewer.php?view_id=7&clip_id=2980&meta_id=154736"
INNER = "https://encinitas.granicus.com/MetaViewer.php?meta_id=154736&view=1"


def resp(body, ctype):
    return mock.Mock(status_code=200, content=body, headers={"Content-Type": ctype})


class ViewerWrapperTest(unittest.TestCase):
    def setUp(self):
        self.dest = Path(tempfile.mkdtemp()) / "x.pdf"

    def run_dl(self, second):
        with mock.patch.object(civic_utils.http, "get",
                               side_effect=[resp(WRAPPER, "text/html"), second]) as get, \
                mock.patch.object(civic_utils, "log_failure") as logged, \
                mock.patch.object(civic_utils, "save_failure_fixture", return_value=None):
            ok = civic_utils.download_pdf(URL, self.dest)
        return ok, get, logged

    def test_iframe_document_is_fetched(self):
        ok, get, logged = self.run_dl(resp(b"%PDF-1.4 body", "application/pdf"))
        self.assertTrue(ok)
        self.assertEqual(get.call_count, 2)
        self.assertEqual(get.call_args_list[1].args[0], INNER)
        self.assertTrue(self.dest.read_bytes().startswith(b"%PDF"))
        logged.assert_not_called()

    def test_wrapper_pointing_at_html_fails_after_two_fetches(self):
        ok, get, logged = self.run_dl(resp(WRAPPER, "text/html"))
        self.assertFalse(ok)
        self.assertEqual(get.call_count, 2)
        logged.assert_called_once()

    def test_wrapper_to_other_host_is_not_followed(self):
        evil = (b'<html><iframe NAME="DocumentViewerInternalFrame" '
                b'SRC="https://other.example.org/x.pdf"></iframe></html>')
        with mock.patch.object(civic_utils.http, "get",
                               side_effect=[resp(evil, "text/html")]) as get, \
                mock.patch.object(civic_utils, "log_failure") as logged, \
                mock.patch.object(civic_utils, "save_failure_fixture", return_value=None):
            ok = civic_utils.download_pdf(URL, self.dest)
        self.assertFalse(ok)
        self.assertEqual(get.call_count, 1)
        logged.assert_called_once()

    def test_empty_inner_response_writes_no_marker_and_logs(self):
        ok, get, logged = self.run_dl(resp(b"", "text/html"))
        self.assertFalse(ok)
        self.assertFalse(civic_utils.nofile_marker(self.dest).exists())
        logged.assert_called_once()

    def test_failure_records_inner_url(self):
        ok, get, logged = self.run_dl(resp(WRAPPER, "text/html"))
        self.assertEqual(logged.call_args.kwargs["url"], INNER)


if __name__ == "__main__":
    unittest.main()
