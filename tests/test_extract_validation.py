#!/usr/bin/env python3
"""An extraction record keeps only the keys the schema and pipeline define.

Seen 2026-11: the model sometimes echoes junk top-level keys ("hhh", "prompt",
"input", "structured_output"). They pass the votes check and sit in the data.

    python3 -m unittest discover -s tests -v
"""

import json
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

# extract_structured reads config at import; CI has neither config.local.yaml
# nor AWS, so serve every key its default.
import config  # noqa: E402

with mock.patch.object(config, "_load", return_value={}):
    from transforms import extract_structured as es  # noqa: E402
_normalize_record = es._normalize_record


class StrayKeys(unittest.TestCase):
    def test_junk_keys_dropped_and_known_kept(self):
        raw = {"votes": [], "housing_items": [], "hhh": "1", "prompt": "{}",
               "_source": "a.txt", "votes_note": "none recorded",
               "advocacy_score": 1}
        rec = _normalize_record(raw)
        self.assertNotIn("hhh", rec)
        self.assertNotIn("prompt", rec)
        for k in ("votes", "housing_items", "_source", "votes_note", "advocacy_score"):
            self.assertIn(k, rec)

    def test_record_without_votes_rejected(self):
        self.assertIsNone(_normalize_record({"hhh": "1"}))


class Clean(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / "bad.json").write_text(json.dumps({"votes": [1], "hhh": "1"}))
        (self.dir / "good.json").write_text(json.dumps({"votes": [], "notes": "n"}))
        (self.dir / "state.json").write_text(json.dumps({"hhh": 1}))  # not a record
        p = mock.patch.object(es, "STRUCTURED_DIR", self.dir)
        p.start()
        self.addCleanup(p.stop)

    def read(self, name):
        return json.loads((self.dir / name).read_text())

    def test_dry_run_writes_nothing(self):
        es.cmd_clean(Namespace(dry_run=True))
        self.assertIn("hhh", self.read("bad.json"))

    def test_clean_rewrites_only_records_with_stray_keys(self):
        es.cmd_clean(Namespace(dry_run=False))
        self.assertEqual(self.read("bad.json"), {"votes": [1]})
        self.assertEqual(self.read("good.json"), {"votes": [], "notes": "n"})
        self.assertEqual(self.read("state.json"), {"hhh": 1})


NOISE = ("ITEM No.11; c9920 LOQLwI - .— H ubmom “.mL $990.0 w - 1 _..E_cxm_ E 255. "
         "__®>:o$9c_ cw 53> 226$ EmU cog: commmaé _ mczmﬂ m. Emmi 9 Ecstoqqo cw m>mc m>> . "
         ".55. 50,2 mcozmczmmb J 4523; can E52 538 EOE m5 6 _ qmg 52m Em; mEmcwmoO ")
AGENDA = ("OCEANSIDE HARBOR DIVISION AGENDA. The meeting of the Harbor and Beaches Advisory "
          "Committee will be held by Zoom. Approval of the minutes of the regular meeting. ")
PLANS = "BLDG. 11 EV-R 24'-0\" DRIVE AISLE PAD 146.2 TW@FG PROPOSED 4\" PVC STORM DRAIN "
SPANISH = "Fecha: Miércoles, 25 de marzo de 2026. Ubicación: Sala del Consejo, Cuarta Avenida. "


class CanonicalAgency(unittest.TestCase):
    def test_folder_names_the_agency(self):
        import civic_utils
        src = civic_utils.DATA_DIR / "oceanside" / "documents" / "x-agenda.txt"
        self.assertEqual(es.canonical_agency(src, "Oceanside Public Library"), "City of Oceanside")
        self.assertEqual(es.canonical_agency(Path("/tmp/x.txt"), "Carlsbad"), "Carlsbad")


class UntrackedBody(unittest.TestCase):
    def test_listed_body_and_its_parts_are_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "doc-index.json").write_text(json.dumps({"documents": {
                "a-agenda.txt": {"body": "Library Board of Trustees"},
                "b-agenda.txt": {"body": "Housing Commission"}}}))
            agencies = {"oceanside": {"skip_extract_bodies": ["library board of trustees"]}}
            with mock.patch.object(es, "load_agencies", return_value=agencies), \
                    mock.patch.object(es, "agency_data_dir", return_value=Path(d)), \
                    mock.patch.object(es, "_untracked", None):
                self.assertEqual(es.untracked_body(Path("a-agenda.txt")), "Library Board of Trustees")
                self.assertTrue(es.untracked_body(Path("a-agenda-part03.txt")))
                self.assertIsNone(es.untracked_body(Path("b-agenda.txt")))

    def test_dated_and_amended_titles_match_but_longer_names_do_not(self):
        skip = {"youth commission", "arts commission"}
        self.assertTrue(es._skipped_by("Youth Commission - March 1, 2023", skip))
        self.assertTrue(es._skipped_by("Amended Youth Commission Special Meeting", skip))
        self.assertFalse(es._skipped_by("Arts Commissioners Forum", skip))
        self.assertFalse(es._skipped_by("Planning Commission", skip))

    def test_skip_unwatched_marks_backlog_and_unmarks_when_watched_again(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            docs = root / "documents"
            docs.mkdir()
            (root / "doc-index.json").write_text(json.dumps({"documents": {
                "a-agenda.txt": {"body": "Library Board of Trustees - Jan 5, 2026"},
                "b-agenda.txt": {"body": "Planning Commission"}}}))
            for n in ("a-agenda.txt", "b-agenda.txt"):
                (docs / n).write_text("text")
            structured = root / "structured"
            structured.mkdir()
            agencies = {"x": {"skip_extract_bodies": ["Library Board of Trustees"]}}
            with mock.patch.object(es, "load_agencies", return_value=agencies), \
                    mock.patch.object(es, "agency_data_dir", return_value=root), \
                    mock.patch.object(es, "agency_docs_dir", return_value=docs), \
                    mock.patch.object(es, "STRUCTURED_DIR", structured), \
                    mock.patch.object(es, "_untracked", None):
                es.cmd_skip_unwatched(Namespace(dry_run=False))
                self.assertTrue(es.has_skip_marker(docs / "a-agenda.txt"))
                self.assertFalse(es.has_skip_marker(docs / "b-agenda.txt"))
                es._untracked = {}  # the body is watched again
                self.assertFalse(es.has_skip_marker(docs / "a-agenda.txt"))


class YimbyFirst(unittest.TestCase):
    def test_backlog_runs_yimby_first_then_smallest(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            docs = root / "x" / "documents"
            docs.mkdir(parents=True)
            (root / "x" / "doc-index.json").write_text(json.dumps({"documents": {
                "pc.txt": {"body": "Planning Commission"}}}))
            files = {"parks.txt": "Parks and Recreation trail update. " * 2,
                     "packet.txt": "Item 4: rezone 12 parcels. " * 40,
                     "pc.txt": "Call to order. " * 80}
            for n, t in files.items():
                (docs / n).write_text(t)
            cache = root / "priority-cache.json"
            with mock.patch.object(es, "load_agencies", return_value={"x": {}}), \
                    mock.patch.object(es, "agency_data_dir", lambda s: root / s), \
                    mock.patch.object(es, "PRIORITY_CACHE", cache), \
                    mock.patch.object(es, "_bodies", None), \
                    mock.patch.object(es, "_priority_cache", None):
                items = sorted((("doc", docs / n) for n in files), key=es._backlog_key)
                self.assertEqual([p.name for _, p in items], ["packet.txt", "pc.txt", "parks.txt"])
                es.save_priority_cache()
                self.assertEqual(json.loads(cache.read_text())["x/parks.txt"][1], False)
                # The cached verdict is reused until the file changes size.
                (docs / "parks.txt").write_text("Approve the ADU ordinance.")
                self.assertTrue(es.is_yimby(docs / "parks.txt"))
                # A second writer's entries survive this one's save.
                cache.write_text(json.dumps({"y/other.txt": [5, True]}))
                es.save_priority_cache()
                self.assertIn("y/other.txt", json.loads(cache.read_text()))
                # A cache that is valid JSON but not a dict is ignored, not a crash.
                cache.write_text("[]")
                es._priority_cache = None
                self.assertTrue(es.is_yimby(docs / "parks.txt"))

    def test_transcript_takes_its_meetings_body(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            mdir = root / "san_diego" / "meetings" / "sdpc-20261015"
            mdir.mkdir(parents=True)
            (mdir / "meeting.json").write_text(json.dumps({"body": "Planning Commission"}))
            t = root / "transcripts" / "sdpc-20261015-transcript.txt"
            t.parent.mkdir()
            t.write_text("Call to order. Roll call.")
            with mock.patch.object(es, "_MEETING_DIR_CACHE", {"sdpc-20261015": mdir}), \
                    mock.patch.object(es, "_priority_cache", {}):
                self.assertEqual(es._source_owner(t), ("san_diego", "Planning Commission"))
                self.assertTrue(es.is_yimby(t))


class OcrNoise(unittest.TestCase):
    def test_noise_is_garbled_and_real_text_is_not(self):
        self.assertEqual(es.is_skippable(NOISE * 3), "garbled_pdf")
        for clean in (AGENDA, PLANS, SPANISH):
            self.assertIsNone(es.is_skippable(clean * 5), clean[:20])

    def test_a_long_packet_with_readable_text_inside_is_kept(self):
        packet = NOISE * 300 + AGENDA * 300 + NOISE * 300
        self.assertFalse(es.is_ocr_noise(packet))
        self.assertTrue(es.is_ocr_noise(NOISE * 900))


if __name__ == "__main__":
    unittest.main()
