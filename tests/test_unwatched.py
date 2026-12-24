import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scrapers"))
sys.path.insert(0, str(ROOT / "scripts"))
import civic_utils  # noqa: E402
import onbase  # noqa: E402
import purge_unwatched as purge  # noqa: E402

AGENCIES = {"sd": {"skip_extract_bodies": ["Rules Committee"]}}


class Unwatched(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(civic_utils, "load_agencies", lambda enabled_only=True: AGENCIES)
        p.start()
        self.addCleanup(p.stop)

    def test_listed_body_only(self):
        self.assertTrue(civic_utils.unwatched("sd", "Rules Committee - Jan 5"))
        self.assertTrue(civic_utils.unwatched("sd", "Amended Rules Committee"))
        self.assertFalse(civic_utils.unwatched("sd", "City Council"))
        self.assertFalse(civic_utils.unwatched("sd", ""))
        self.assertFalse(civic_utils.unwatched("other", "Rules Committee"))

    def test_onbase_lists_but_does_not_download(self):
        row = {"id": 7, "date": "2026-12-01", "body": "Rules Committee", "name": "Rules",
               "time": "", "docs": ["agenda"]}
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(onbase, "unwatched", civic_utils.unwatched), \
                mock.patch.object(onbase, "download_pdf") as dl:
            site = mock.Mock(prefix="obcc", base="https://x")
            state = {}
            n = onbase.fetch_meeting(site, row, "sd", Path(d), Path(d) / "m", state)
            self.assertEqual(n, 0)
            dl.assert_not_called()
            self.assertTrue((Path(d) / "m" / "obcc-7" / "meeting.json").exists())
            self.assertTrue(state["meetings"]["obcc-7"]["items_done"])
            state["meetings"]["obcc-8"] = {"date": "12/02/2026", "body": "City Council"}
            state["meetings"]["obcc-9"] = {"date": "12/02/2026", "body": "Rules Committee"}
            self.assertEqual(onbase.items_queue(state, {"obcc"}, "2020-01-01", "sd"),
                             [("2026-12-02", "obcc", "8")])

    def test_purge_keeps_listing_and_watched_docs(self):
        with tempfile.TemporaryDirectory() as d:
            data = Path(d)
            (data / "sd" / "meetings" / "r-1").mkdir(parents=True)
            (data / "sd" / "meetings" / "r-1" / "meeting.json").write_text(
                json.dumps({"body": "Rules Committee"}))
            (data / "sd" / "state.json").write_text(json.dumps({"meetings": {
                "r-1": {"date": "12/01/2026"},
                "cc-1": {"date": "12/01/2026", "title": "City Council - Dec 1"}}}))
            docs = data / "sd" / "documents"
            docs.mkdir()
            for n in ("r-1-agenda.pdf", "r-1-agenda.txt", "r-1-agenda.txt.skip",
                      "r-1-agenda-part02.txt", "cc-1-agenda.txt"):
                (docs / n).write_text("x")
            with mock.patch.object(purge, "DATA_DIR", data), \
                    mock.patch.object(purge, "TRANSCRIPTS_DIR", data / "transcripts"), \
                    mock.patch.object(purge, "AUDIO_DIR", data / "audio"), \
                    mock.patch.object(purge, "agency_docs_dir", lambda s: data / s / "documents"), \
                    mock.patch.object(purge, "agency_meetings_dir", lambda s: data / s / "meetings"), \
                    mock.patch.object(purge, "load_agencies", lambda enabled_only=True: AGENCIES), \
                    mock.patch.object(purge, "rebuild_doc_index") as rebuild:
                purge.main(["--no-s3"])
                self.assertEqual(len(list(docs.iterdir())), 5)  # dry run deletes nothing
                purge.main(["--apply", "--no-s3"])
                rebuild.assert_called_once()
            self.assertEqual([f.name for f in docs.iterdir()], ["cc-1-agenda.txt"])
            self.assertTrue((data / "sd" / "meetings" / "r-1" / "meeting.json").exists())


if __name__ == "__main__":
    unittest.main()
