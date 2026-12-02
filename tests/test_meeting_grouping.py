"""One merged record per real meeting.

Seen 2026-12: 3,501 merged meetings for about 2,650 real ones. The model's own
meeting_id split a meeting across records, and one meeting scraped twice
(Granicus event and clip, Swagit re-posts, Oceanside records site beside a
KOCT transcript) merged twice.

    python3 -m unittest discover -s tests -v
"""

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from transforms import meeting_merge as mm


def m(body, date, **kw):
    return {"body": body, "date": date, **kw}


class Canonical(unittest.TestCase):
    def test_same_body_and_date_join(self):
        meetings = {
            "pc-2025-06-23": ("oceanside", m("Planning Commission", "06/23/2025")),
            "osr-planning-commission-20250623": ("oceanside", m("Planning Commission", "6/23/2025")),
            "osr-housing-commission-20250623": ("oceanside", m("Housing Commission", "6/23/2025")),
        }
        c = mm.canonical_ids(meetings)
        self.assertEqual(c["pc-2025-06-23"], c["osr-planning-commission-20250623"])
        self.assertNotEqual(c["pc-2025-06-23"], c["osr-housing-commission-20250623"])

    def test_two_sessions_that_day_stay_apart(self):
        meetings = {
            "1247812": ("oceanside", m("City Council", "11/19/2025", time="3:30 PM")),
            "1355908": ("oceanside", m("City Council", "11/19/2025", time="4:30 PM")),
            "clip-1": ("encinitas", m("City Council", "08/12/2026",
                                      title="Special City Council Meeting - 4:00 p.m.")),
            "clip-2": ("encinitas", m("City Council", "08/12/2026",
                                      title="Regular City Council Meeting 6:00 p.m.")),
            "evt-9": ("encinitas", m("City Council", "08/12/2026", superseded_by="clip-1",
                                     title="Regular City Council Meeting 6:00 p.m.")),
        }
        c = mm.canonical_ids(meetings)
        self.assertNotEqual(c["1247812"], c["1355908"])
        self.assertNotEqual(c["clip-1"], c["clip-2"])
        # A wrong superseded_by does not cross sessions; the title places it.
        self.assertEqual(c["evt-9"], c["clip-2"])

    def test_superseded_and_additional_join(self):
        meetings = {
            "evt-1": ("encinitas", m("Arts", "07/02/2026", superseded_by="clip-1")),
            "clip-1": ("encinitas", m("Arts Committee", "07/02/2026")),
            "cb-cc-20250304": ("carlsbad", m("City Council", "03/04/2025", same_day_role="primary")),
            "cb-cc-20250304v1": ("carlsbad", m("City Council", "03/04/2025", same_day_role="additional",
                                               same_day_meetings=["cb-cc-20250304"])),
        }
        c = mm.canonical_ids(meetings)
        self.assertEqual(c["evt-1"], "clip-1")
        self.assertEqual(c["cb-cc-20250304v1"], "cb-cc-20250304")


class RecordMeeting(unittest.TestCase):
    def test_filename_beats_model_id(self):
        known = {"cb-city-council-20251209", "cb-city"}
        rec = {"meeting_id": "carlsbad-cc-2025-12-09",
               "_source": "cb-city-council-20251209-agenda-part02.txt"}
        self.assertEqual(mm.record_meeting_id(rec, known), "cb-city-council-20251209")

    def test_transcript_and_unknown(self):
        known = {"pc-2025-06-23"}
        self.assertEqual(mm.record_meeting_id(
            {"meeting_id": "oceanside-pc-2025-06-23", "_source": "pc-2025-06-23-transcript.txt"},
            known), "pc-2025-06-23")
        self.assertEqual(mm.record_meeting_id(
            {"meeting_id": "sandag-rpc-2026-05-29", "_source": "sandag-rpc-2026-05-29-transcript.txt"},
            known), "sandag-rpc-2026-05-29")


class PruneAndChange(unittest.TestCase):
    def setUp(self):
        import tempfile
        from unittest import mock
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.merged = root / "meetings"
        self.merged.mkdir()
        self.structured = root
        self.p = [mock.patch.object(mm, "MERGED_DIR", self.merged),
                  mock.patch.object(mm, "STRUCTURED_DIR", self.structured)]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in self.p:
            p.stop()
        self.tmp.cleanup()

    def test_prune_removes_only_stale(self):
        (self.merged / "live.json").write_text("{}")
        (self.merged / "gone.json").write_text("{}")
        state = {"live": {}, "gone": {}}
        removed = mm.prune_stale({"live": []}, state)
        self.assertEqual(removed, ["gone"])
        self.assertTrue((self.merged / "live.json").exists())
        self.assertEqual(list(state), ["live"])

    def test_rewritten_source_remerges(self):
        import os
        src = self.structured / "a-agenda.json"
        src.write_text("{}")
        by = {"a": [{"_file": "a-agenda.json"}]}
        state = {"a": {"source_files": mm.source_files(by["a"])}}
        self.assertEqual(mm.find_changed_meetings(by, state), [])
        st = src.stat()
        os.utime(src, (st.st_atime, st.st_mtime + 10))
        self.assertEqual(mm.find_changed_meetings(by, state), ["a"])


if __name__ == "__main__":
    unittest.main()
