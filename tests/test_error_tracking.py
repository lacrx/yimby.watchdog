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


    def test_two_failures_on_different_urls_send_the_same_fingerprint(self):
        """Runs the real SDK, so a renamed scope API fails here instead of silently."""
        try:
            import sentry_sdk
            from sentry_sdk.transport import Transport
        except ImportError:
            self.skipTest("sentry-sdk not installed")

        events = []

        class Capture(Transport):
            def capture_envelope(self, envelope):
                events.extend(i.payload.json for i in envelope.items if i.type == "event")

        sentry_sdk.init(dsn="http://k@127.0.0.1:9/3", transport=Capture(), default_integrations=False)
        try:
            with tempfile.TemporaryDirectory() as tmp, \
                 mock.patch.object(civic_utils, "ERRORS_LOG", Path(tmp) / "e.jsonl"), \
                 mock.patch.object(civic_utils, "ERROR_TRACKING", True):
                civic_utils.log_failure("del_mar", "download", url="https://x/1", msg="non-PDF")
                civic_utils.log_failure("del_mar", "download", url="https://x/2", msg="non-PDF")
            sentry_sdk.flush(2)
        finally:
            sentry_sdk.init(dsn=None)
        self.assertEqual(len(events), 2)
        for e in events:
            self.assertEqual(e["fingerprint"], ["agency_failed", "del_mar", "download"])
            self.assertEqual(e["tags"]["agency"], "del_mar")


if __name__ == "__main__":
    unittest.main()
