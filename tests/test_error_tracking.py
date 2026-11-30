"""One broken scraper is one GlitchTip issue, whatever URL or status it failed on."""
import os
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

    def test_detail_goes_to_glitchtip_not_errors_jsonl(self):
        events = capture_events(self, lambda: civic_utils.log_failure(
            "", "Meeting merge", rc=1, detail="x" * 9000 + "TypeError: unhashable"))
        line = (Path(self.tmp) / "e.jsonl").read_text()
        self.assertNotIn("detail", line)
        ctx = events[0]["contexts"]["failure"]
        self.assertTrue(ctx["detail"].endswith("TypeError: unhashable"))
        self.assertEqual(len(ctx["detail"]), civic_utils.MAX_DETAIL_CHARS)
        self.assertEqual(events[0]["tags"]["rc"], "1")

    def test_same_exception_site_is_sent_once_per_process(self):
        def run():
            civic_utils._reported_exceptions.clear()
            for doc in ("a", "b", "c"):
                try:
                    {}[doc]
                except KeyError as exc:
                    civic_utils.report_exception(exc, phase="extract")
            try:
                1 / 0
            except ZeroDivisionError as exc:
                civic_utils.report_exception(exc, phase="extract")
        events = capture_events(self, run)
        types = [e["exception"]["values"][-1]["type"] for e in events]
        self.assertEqual(types, ["KeyError", "ZeroDivisionError"])
        self.assertEqual(events[0]["tags"]["phase"], "extract")

    def test_civic_log_report_skips_errors_jsonl_and_sends_the_tail(self):
        import civic_log
        with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False) as f:
            f.write("".join(f"line {i}\n" for i in range(200)))
        self.addCleanup(os.unlink, f.name)
        events = capture_events(self, lambda: civic_log.main(
            ["report", "--agency", "vista", "--phase", "escribe sweep", "--rc", "1",
             "--log-tail", f.name]))
        self.assertFalse((Path(self.tmp) / "e.jsonl").exists())
        detail = events[0]["contexts"]["failure"]["detail"].splitlines()
        self.assertEqual(len(detail), civic_log.TAIL_LINES)
        self.assertEqual(detail[-1], "line 199")
        self.assertEqual(events[0]["fingerprint"], ["agency_failed", "vista", "escribe sweep"])

    def test_civic_log_fail_with_a_missing_log_still_records(self):
        import civic_log
        events = capture_events(self, lambda: civic_log.main(
            ["fail", "--phase", "Meeting merge", "--rc", "1", "--log-tail", "/nonexistent"]))
        self.assertIn("Meeting merge", (Path(self.tmp) / "e.jsonl").read_text())
        self.assertNotIn("detail", events[0]["contexts"]["failure"])

    def test_titles(self):
        t = civic_utils.failure_title
        self.assertEqual(t({"agency": "del_mar", "phase": "download", "msg": "non-PDF"}),
                         "del_mar download failed: non-PDF")
        self.assertEqual(t({"agency": "", "phase": "Meeting merge", "rc": 1}),
                         "pipeline: Meeting merge failed (rc=1)")
        self.assertEqual(t({"agency": "vista", "phase": "Vista fetch", "rc": 124, "timed_out": True}),
                         "vista Vista fetch failed (timed out)")

    def test_circuit_breaker_is_one_issue_per_queue(self):
        sys.path.insert(0, str(Path(civic_utils.__file__).parent / "transforms"))
        import config
        # Without config.local.yaml (CI, the factory's test image) config goes to SSM.
        with mock.patch.object(config, "_load", lambda: {}):
            import extract_structured as es
        events = capture_events(self, lambda: (es._report_breaker("hot", "exit_code_empty", 5),
                                               es._report_breaker("hot", "timeout", 3)))
        self.assertEqual([e["fingerprint"] for e in events],
                         [["agency_failed", "-", "Extraction circuit breaker (hot)"]] * 2)
        self.assertFalse((Path(self.tmp) / "e.jsonl").exists())

    def test_report_exception_ignores_a_non_exception(self):
        with mock.patch.object(civic_utils, "ERROR_TRACKING", True):
            civic_utils.report_exception("not an exception")

    def test_release_is_the_checked_out_commit(self):
        rel = civic_utils._release()
        if rel is None:
            self.skipTest("no .git here")
        self.assertRegex(rel, r"^[0-9a-f]{12}$")


def capture_events(test, action):
    """Run `action` with ERROR_TRACKING on and the real SDK sending to a list."""
    try:
        import sentry_sdk
        from sentry_sdk.transport import Transport
    except ImportError:
        test.skipTest("sentry-sdk not installed")
    os.environ.setdefault("SENTRY_AGENT_HINTS", "0")
    events = []

    class Capture(Transport):
        def capture_envelope(self, envelope):
            events.extend(i.payload.json for i in envelope.items if i.type == "event")

    sentry_sdk.init(dsn="http://k@127.0.0.1:9/3", transport=Capture(), default_integrations=False)
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    test.tmp = tmp.name
    try:
        with mock.patch.object(civic_utils, "ERRORS_LOG", Path(tmp.name) / "e.jsonl"), \
             mock.patch.object(civic_utils, "ERROR_TRACKING", True):
            action()
        sentry_sdk.flush(2)
    finally:
        sentry_sdk.init(dsn=None)
    return events


if __name__ == "__main__":
    unittest.main()
