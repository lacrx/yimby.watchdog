"""sd_hearing_officer: meeting date from the link text, public comment skipped, paging stops at since."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scrapers"))

import sd_hearing_officer as ho  # noqa: E402

# Shape of the sandiego.gov agendas view on 2026-12-29: the <time> is the posting date.
PAGE0 = """<div class="view-content">
<p class="date"><time datetime="2026-12-16T14:50:13-08:00">12/16/2026</time></p>
<p><a href="/sites/default/files/2026-12/hearing-officer-agenda-december-16-2026_1.pdf">Hearing Officer Agenda December 16, 2026</a></p>
<ul><li><a href="/sites/default/files/2026-12/public-comment-attachments-combined_2.pdf">Public Comment Attachments - Revised 12/16 at 6 am</a></li>
<li><a href="/sites/default/files/2026-12/ho-public-comment.xlsx">Public Comment Spreadsheet</a></li></ul>
<p class="date"><time datetime="2026-07-10T09:00:00-08:00">07/10/2026</time></p>
<p><a href="/sites/default/files/2026-07/ho-agenda-july-22-2026_0.pdf">Hearing Officer July 22, 2026 Meeting Agenda</a></p>
</div><a href="?page=1">next</a>"""
PAGE1 = """<div class="view-content">
<p><a href="/sites/default/files/2025-12/ho-agenda-december-17-2025.pdf">Hearing Officer December 17, 2025 Meeting Agenda</a></p>
</div>"""


class TestHearingOfficer(unittest.TestCase):
    def test_parse_page(self):
        rows = ho.parse_page(PAGE0, "agenda", ho.BASE + "agendas")
        self.assertEqual([(d, u.rsplit("/", 1)[-1]) for d, u, _ in rows],
                         [("2026-12-16", "hearing-officer-agenda-december-16-2026_1.pdf"),
                          ("2026-07-22", "ho-agenda-july-22-2026_0.pdf")])

    def test_fetch_pages_until_since_and_sets_agenda_url(self):
        def get(url, timeout):
            r = mock.Mock(text=PAGE1 if "page=1" in url else PAGE0)
            if "minutes" in url:
                r.text = ""
            r.raise_for_status = lambda: None
            return r
        sess = mock.Mock(headers={})
        sess.get.side_effect = get
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(ho, "agency_data_dir", lambda s: Path(d)), \
                mock.patch.object(ho.http, "session", lambda: sess), \
                mock.patch.object(ho.time, "sleep"), \
                mock.patch.object(ho, "download_pdf", return_value=False) as dl:
            state = {}
            ho.fetch("san_diego", state, float("inf"), "2026-07-13")
            urls = sorted(c.args[0].rsplit("/", 1)[-1] for c in dl.call_args_list)
            meta = ho.load_json(Path(d) / "meetings" / "sdho-20261216" / "meeting.json")
        self.assertEqual(urls, ["hearing-officer-agenda-december-16-2026_1.pdf",
                                "ho-agenda-july-22-2026_0.pdf"])
        self.assertIn("page=1", " ".join(c.args[0] for c in sess.get.call_args_list))
        self.assertTrue(meta["agenda_url"].endswith("december-16-2026_1.pdf"))
        self.assertIn("sdho-20260722", state["meetings"])

    def test_stops_paging_when_a_page_is_all_held(self):
        def get(url, timeout):
            r = mock.Mock(text="" if "minutes" in url else (PAGE1 if "page=1" in url else PAGE0))
            r.raise_for_status = lambda: None
            return r
        sess = mock.Mock(headers={})
        sess.get.side_effect = get
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(ho, "agency_data_dir", lambda s: Path(d)), \
                mock.patch.object(ho.http, "session", lambda: sess), \
                mock.patch.object(ho.time, "sleep"), \
                mock.patch.object(ho, "download_pdf", return_value=False):
            docs = Path(d) / "documents"
            docs.mkdir(parents=True)
            for iso, u, _ in ho.parse_page(PAGE0, "agenda", ho.BASE):
                ho._dest(docs, iso, "agenda", u).write_bytes(b"%PDF-")
            ho.fetch("san_diego", {}, float("inf"), "2020-01-01")
        self.assertNotIn("page=1", " ".join(c.args[0] for c in sess.get.call_args_list))


if __name__ == "__main__":
    unittest.main()
