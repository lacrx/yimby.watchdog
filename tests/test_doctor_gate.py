"""pipeline_doctor counts an enforce-mode gate skip as a skip, not backlog."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pipeline_doctor  # noqa: E402
from transforms import decision_gate  # noqa: E402


class DoctorGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        docs = root / "town" / "documents"
        docs.mkdir(parents=True)
        (root / "structured").mkdir()
        self.low, self.high = "notice of meeting " * 50, "approve contract for $5,000 " * 50
        (docs / "a.txt").write_text(self.low)
        (docs / "b.txt").write_text(self.high)
        self.log = root / "decision-gate.jsonl"
        self.log.write_text("".join(
            json.dumps({"key": decision_gate.text_key(t), "p": p, "model": decision_gate.MODEL,
                        "q": decision_gate.QUESTION_ID}) + "\n"
            for t, p in ((self.low, 0.02), (self.high, 0.9))))
        self.patches = [
            mock.patch.object(pipeline_doctor, "load_agencies", return_value={"town": {}}),
            mock.patch.object(pipeline_doctor, "agency_data_dir", side_effect=lambda s: root / s),
            mock.patch.object(pipeline_doctor, "STRUCTURED_DIR", root / "structured"),
            mock.patch.object(pipeline_doctor, "_has_skip_marker", return_value=False),
            mock.patch.object(pipeline_doctor, "predict_relevance", return_value=(True, 0.9)),
            mock.patch.object(decision_gate, "LOG_PATH", self.log),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def count(self, mode):
        with mock.patch.dict(os.environ, {"DECISION_GATE": mode}), \
                mock.patch.object(decision_gate.requests, "post") as post:
            remaining, skipped = pipeline_doctor._count_remaining()
            post.assert_not_called()
        return sorted(f.name for f in remaining), skipped

    def test_enforce_counts_low_score_as_skip(self):
        self.assertEqual(self.count("enforce"), (["b.txt"], 1))

    def test_shadow_counts_both_as_backlog(self):
        self.assertEqual(self.count("shadow"), (["a.txt", "b.txt"], 0))


if __name__ == "__main__":
    unittest.main()
