"""One broken scraper is one GlitchTip issue, whatever URL or status it failed on."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import civic_utils  # noqa: E402


class ErrorTracking(unittest.TestCase):
    def test_fingerprint_ignores_url_and_status(self):
        a = {"agency": "del_mar", "phase": "download", "url": "https://x/1", "status": 200}
        b = {"agency": "del_mar", "phase": "download", "url": "https://x/2", "status": 503}
        self.assertEqual(civic_utils.failure_fingerprint(a), civic_utils.failure_fingerprint(b))
        c = dict(a, phase="etrakit host")
        self.assertNotEqual(civic_utils.failure_fingerprint(a), civic_utils.failure_fingerprint(c))

    def test_log_failure_without_dsn_writes_the_file_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "errors.jsonl"
            with mock.patch.object(civic_utils, "ERRORS_LOG", log), \
                 mock.patch.object(civic_utils, "ERROR_TRACKING", False):
                entry = civic_utils.log_failure("del_mar", "download", msg="non-PDF response")
            self.assertEqual(entry["agency"], "del_mar")
            self.assertEqual(log.read_text().count("\n"), 1)


if __name__ == "__main__":
    unittest.main()
