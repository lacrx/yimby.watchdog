import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scrapers"))
import onbase  # noqa: E402


class ItemsQueue(unittest.TestCase):
    def test_newest_first_skips_done_and_old(self):
        state = {"meetings": {
            "obcc-1": {"date": "03/02/2024"},
            "obcm-2": {"date": "12/09/2026"},
            "obcc-3": {"date": "06/01/2025", "items_done": True},
            "obcc-4": {"date": "05/05/2019"},      # before attachments_since
            "clip-9": {"date": "12/10/2026"},      # not an OnBase meeting
        }}
        self.assertEqual(onbase.items_queue(state, {"obcc", "obcm"}, "2020-01-01"),
                         [("2026-12-09", "obcm", "2"), ("2024-03-02", "obcc", "1")])


class FetchItemsRetry(unittest.TestCase):
    """A failed attachment keeps its meeting queued, up to ITEMS_MAX_RETRIES runs."""

    def run_once(self, docs, entry, download):
        site = mock.Mock(prefix="obcc")
        site.doc_url.side_effect = lambda m, t, i, p: f"https://x/doc?publishId={p}"
        site.get.side_effect = lambda path, **kw: (
            "loadAgendaItem(7)" if path.endswith("ViewMeetingAgenda") else
            '<a href="/x/Documents/DownloadFile/a.pdf?publishId=11">A</a>'
            '<a href="/x/Documents/DownloadFile/b.pdf?publishId=12">B</a>')
        with mock.patch.object(onbase, "download_pdf", side_effect=download), \
                mock.patch.object(onbase, "extract_text"):
            return onbase.fetch_items(site, "5", "2025-01-01", docs, entry)

    def test_failure_retries_then_gives_up(self):
        with tempfile.TemporaryDirectory() as d:
            entry = {}
            for _ in range(onbase.ITEMS_MAX_RETRIES):
                self.run_once(Path(d), entry, lambda url, dest: "publishId=11" in url)
                self.assertNotIn("items_done", entry)
            self.run_once(Path(d), entry, lambda url, dest: False)
            self.assertTrue(entry["items_done"])

    def test_error_page_raises_and_leaves_meeting_queued(self):
        sess = mock.Mock()
        sess.get.return_value = mock.Mock(
            text="\r\n<html><head><title>Error - OnBase Agenda Online</title>", status_code=200)
        site = onbase.Site("211agendaonlinecouncil", sess)
        entry = {}
        with mock.patch.object(onbase.time, "sleep"):
            with self.assertRaises(RuntimeError):
                onbase.fetch_items(site, "5", "2025-01-01", Path("."), entry)
        self.assertNotIn("items_done", entry)

    def test_success_or_marker_marks_done(self):
        with tempfile.TemporaryDirectory() as d:
            def dl(url, dest):
                if "publishId=12" in url:  # the source has no file: settled, not failing
                    onbase.nofile_marker(dest).write_text("{}")
                    return False
                return True
            entry = {}
            self.assertEqual(self.run_once(Path(d), entry, dl), 1)
            self.assertTrue(entry["items_done"])
