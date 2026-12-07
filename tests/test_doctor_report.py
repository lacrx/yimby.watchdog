"""The doctor sends only findings worth a person to GlitchTip, one issue per shape."""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pipeline_doctor  # noqa: E402
from test_error_tracking import capture_events  # noqa: E402

QUIET_OCT = "City of Solana Beach: no dated meeting document since 2026-10-03 (scraper may be blocked or broken)"
QUIET_NOV = "City of Solana Beach: no dated meeting document since 2026-11-03 (scraper may be blocked or broken)"


class LastRunWarnings(unittest.TestCase):
    def test_names_the_latest_runs_failed_phases_only(self):
        import json
        import tempfile
        log = ["[2026-12-02 01:00:01] [local] Starting civic pipeline (mode=local run=R1)",
               "[2026-12-03 01:00:01] [local] Starting civic pipeline (mode=local run=R2)"]
        rows = [{"run_id": "R1", "source": "orchestrator", "phase": "Old"},
                {"run_id": "R2", "source": "orchestrator", "phase": "OCR scanned", "agency": ""},
                {"run_id": "R2", "source": "orchestrator", "phase": "OCR scanned"},
                {"run_id": "R2", "phase": "download", "agency": "oceanside"}]
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
            f.write("\n".join(json.dumps(r) for r in rows) + "\nnot json\n")
        self.assertEqual(pipeline_doctor.last_run_warnings(log, f.name), ("R2", ["OCR scanned"]))
        self.assertEqual(pipeline_doctor.last_run_warnings(log, f.name, "R1"), ("R1", ["Old"]))
        self.assertEqual(pipeline_doctor.last_run_warnings([], f.name), (None, []))
        Path(f.name).unlink()


class ReportFindings(unittest.TestCase):
    def test_loss_is_sent_and_backlog_is_not(self):
        diagnosis = {"findings": [QUIET_OCT, "3 structured record(s) have null date"],
                     "recommendations": []}
        events = capture_events(self, lambda: pipeline_doctor.report_findings(diagnosis))
        self.assertEqual(len(events), 1)
        e = events[0]
        self.assertTrue(e["message"].startswith("doctor: City of Solana Beach"))
        self.assertEqual(e["tags"]["severity"], "loss")
        self.assertEqual(e["tags"]["blocks"], "data")  # the factory's gordian signal
        self.assertEqual(e["contexts"]["failure"]["finding"], QUIET_OCT)
        self.assertIn("unnoticed", e["contexts"]["failure"]["why"])

    def test_a_moving_date_keeps_one_issue(self):
        self.assertEqual(pipeline_doctor.finding_fingerprint(QUIET_OCT),
                         pipeline_doctor.finding_fingerprint(QUIET_NOV))
        other = QUIET_OCT.replace("Solana Beach", "Del Mar")
        self.assertNotEqual(pipeline_doctor.finding_fingerprint(QUIET_OCT),
                            pipeline_doctor.finding_fingerprint(other))

    def test_a_clean_run_and_a_dry_run_send_nothing(self):
        events = capture_events(self, lambda: (
            pipeline_doctor.report_findings({"findings": ["3 structured record(s) have null date"]}),
            pipeline_doctor.report_findings({"findings": [QUIET_OCT]}, dry_run=True),
        ))
        self.assertEqual(events, [])

    def test_without_a_dsn_it_says_so_and_does_not_raise(self):
        with mock.patch.object(pipeline_doctor.civic_utils, "ERROR_TRACKING", False):
            self.assertIsNone(pipeline_doctor.report_findings({"findings": [QUIET_OCT]}))


class SessionLimit(unittest.TestCase):
    def test_names_the_file_extraction_was_on(self):
        lines = [
            "[01:30] data/del_mar/2026-11-30_agenda.txt",
            "[01:31] chunk 2/5",
            "[01:32] Claude AI usage limit reached: session limit",
            "[01:33] unrelated line",
        ]
        self.assertEqual(pipeline_doctor.find_session_limit_files(lines),
                         ["data/del_mar/2026-11-30_agenda.txt"])


class ExtractionStreak(unittest.TestCase):
    def test_a_productive_run_resets_the_streak(self):
        from datetime import datetime
        lines = [
            "[2026-12-01 01:30:00] [local] No new extractions.",
            "[2026-12-01 18:30:00] [local] Extractions: 1 hot + 0 cold = 1 total.",
            "[2026-12-02 01:30:00] [local] No new extractions.",
            "[2026-12-02 18:30:00] [local] No new extractions.",
        ]
        out = pipeline_doctor.get_extraction_streak(lines, now=datetime(2026, 12, 2, 19))
        self.assertEqual(out, {"zero_extraction_runs": 2, "last_productive_run": "2026-12-01"})


if __name__ == "__main__":
    unittest.main()
