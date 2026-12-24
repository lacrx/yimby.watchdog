import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import watchdog_report as wr

LOG = """\
[2026-12-21 01:00:01] [local] Starting civic pipeline (mode=local run=old)
[2026-12-21 04:00:00] [local] Pipeline complete.
[2026-12-22 18:00:01] [local] Starting civic pipeline (mode=local run=eve)
[2026-12-22 18:05:53] [local] ERROR: City of Poway fetch failed (rc=1)
[2026-12-22 19:03:21] [local] Extractions: 13 hot + 0 cold = 13 total.
[2026-12-22 19:04:26] [local] Pipeline complete.
[2026-12-23 01:00:01] [local] Starting civic pipeline (mode=local run=night)
[2026-12-23 01:00:02] [escribe-sweep] ERROR: not ours
[2026-12-23 02:00:00] [local] Extractions: 0 hot + 63 cold = 63 total.
"""


class Runs(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.log = Path(self.dir.name) / "pipeline-cron.log"
        self.log.write_text(LOG)

    def tearDown(self):
        self.dir.cleanup()

    # The pipeline logs naive Pacific time, so the tests do too.
    def test_window_kinds_errors_and_unfinished_run(self):
        rs = wr.runs(self.log, datetime(2026, 12, 22, 8, 0))  # noqa: DTZ001
        self.assertEqual([r["run_id"] for r in rs], ["eve", "night"])
        eve, night = rs
        self.assertEqual((eve["kind"], eve["minutes"], eve["complete"]), ("evening", 64, True))
        self.assertEqual(eve["errors"], ["City of Poway fetch failed (rc=1)"])
        self.assertEqual(eve["extractions"]["total"], 13)
        # Still running (or killed): no end, and another component's ERROR is not counted.
        self.assertEqual((night["kind"], night["complete"], night["minutes"]), ("nightly", False, None))
        self.assertEqual(night["errors"], [])
        self.assertEqual(night["extractions"]["cold"], 63)

    def test_offset_timestamps_compare_with_naive(self):
        self.assertEqual(wr.ts("2026-12-23T05:50:01-08:00"), datetime(2026, 12, 23, 5, 50, 1))  # noqa: DTZ001


class Gordian(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        d = Path(self.dir.name)
        (d / "gordian-state.json").write_text(json.dumps({"issues": {
            "yimby-watchdog/72": {"github": "lacrx/yimby.watchdog#120", "status": "researched",
                                   "verdict": "fixable", "escalated": "2026-12-24T01:15:42",
                                   "researched": "2026-12-24T09:42:05+00:00"},
            "yimby-watchdog/33": {"github": "lacrx/yimby.watchdog#42", "status": "closed",
                                   "escalated": "2026-12-08T01:01:19", "closed": "2026-12-14"},
            "urbanist-bot/9": {"escalated": "2026-12-24T01:00:00"},
        }}))
        (d / "fix-state.json").write_text(json.dumps({"attempts": {"lacrx/yimby.watchdog#120": ["no-pr"]}}))

    def tearDown(self):
        self.dir.cleanup()

    def test_window_project_and_fix_outcome(self):
        g = wr.gordian(datetime(2026, 12, 23, 12, 0), self.dir.name)  # noqa: DTZ001
        self.assertEqual([x["issue"] for x in g], ["yimby-watchdog/72"])
        self.assertEqual(g[0]["fix_attempts"], ["no-pr"])
        self.assertEqual(set(g[0]["events_in_window"]), {"escalated", "researched"})
        week = wr.gordian(datetime(2026, 12, 13, 0, 0), self.dir.name)  # noqa: DTZ001
        self.assertEqual([x["issue"] for x in week], ["yimby-watchdog/33", "yimby-watchdog/72"])

    def test_missing_state_is_none(self):
        self.assertIsNone(wr.gordian(datetime(2026, 12, 23), self.dir.name + "/nope"))  # noqa: DTZ001


if __name__ == "__main__":
    unittest.main()
