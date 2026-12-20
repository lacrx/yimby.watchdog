"""NCTD packets uploaded to the media library but never linked from the listing."""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scrapers"))
import config  # noqa: E402

# nctd reads config at import; CI has neither config.local.yaml nor AWS.
with mock.patch.object(config, "_load", return_value={}):
    import nctd  # noqa: E402

CDN = "https://d4lp5oxce4dvw.cloudfront.net/wp-content/uploads/"


def meeting(mid, body, date, pdf_url=None):
    return {"id": mid, "body": f"NCTD {body}", "date": date, "pdf_url": pdf_url}


class PacketKey(unittest.TestCase):
    def test_names_nctd_uses(self):
        cases = {
            "Board-Agenda-Packet-November-19-2026.pdf": ("Regular Board Meeting", "11/19/2026"),
            "NCTD-Board-Agenda-Packet-November-20-2025.pdf": ("Regular Board Meeting", "11/20/2025"),
            "Revised-Board-Agenda-Packet-June-18-2026.pdf": ("Regular Board Meeting", "06/18/2026"),
            "PAF-Committee-Agenda-Packet-May-21-2026-1.pdf": ("PAF Committee", "05/21/2026"),
            "Executive-Committee-Agenda-Packet-October-13-2026-REVISED.pdf":
                ("Executive Committee", "10/13/2026"),
            "Board-Workshop-Agenda-Packet-July-16-2026.pdf": ("Board Workshop", "07/16/2026"),
        }
        for name, want in cases.items():
            self.assertEqual(nctd._packet_key(name), want, name)

    def test_other_pdfs_are_ignored(self):
        for name in ("Board-Policy-11-Real-Estate.pdf", "ADA-Review-Meeting-Agenda-11.12.2026.pdf",
                     "Board-Agenda-Packet-10_23_2025.pdf"):
            self.assertIsNone(nctd._packet_key(name), name)


class MatchMediaPackets(unittest.TestCase):
    def test_unlinked_board_packet_is_found(self):
        # 2026-11-19: uploaded 2026-11-13, listing still had no Agenda link on 2026-12-01.
        media = [{"date": "2026-11-13T12:59:53",
                  "source_url": CDN + "Board-Agenda-Packet-November-19-2026.pdf"}]
        rows = [meeting("a", "Regular Board Meeting", "11/19/2026")]
        self.assertEqual(nctd.match_media_packets(rows, media),
                         {"a": CDN + "Board-Agenda-Packet-November-19-2026.pdf"})

    def test_newest_upload_wins(self):
        media = [
            {"date": "2026-05-15T09:00:00", "source_url": CDN + "Board-Agenda-Packet-May-21-2026.pdf"},
            {"date": "2026-05-19T09:00:00",
             "source_url": CDN + "Board-Agenda-Packet-May-21-2026-REVISED-1.pdf"},
        ]
        rows = [meeting("a", "Regular Board Meeting", "05/21/2026")]
        self.assertTrue(nctd.match_media_packets(rows, media)["a"].endswith("REVISED-1.pdf"))

    def test_linked_rows_and_other_bodies_are_left_alone(self):
        media = [{"date": "2026-05-15", "source_url": CDN + "PAF-Committee-Agenda-Packet-May-21-2026.pdf"}]
        rows = [meeting("a", "Regular Board Meeting", "05/21/2026"),
                meeting("b", "PAF Committee", "05/21/2026", pdf_url="http://x/linked.pdf")]
        self.assertEqual(nctd.match_media_packets(rows, media), {})


class NestedYearTables(unittest.TestCase):
    def test_past_year_table_inside_current_is_read_once(self):
        # gonctd.com/boardagenda, December 2026: the 2026 table sits inside a 2027 cell.
        html = """<table class="agenda-table"><caption>2027 Board and Committee Meetings</caption>
          <tr><td>Date</td><td>Time</td><td>Meeting</td></tr>
          <tr><td>January 21</td><td>10:00</td><td>Regular Board Meeting</td></tr>
          <tr><td colspan="3"><table class="agenda-table"><caption>2026 Board and Committee Meetings</caption>
            <tr><td>October 22</td><td>10:00</td><td>Regular Board Meeting</td>
                <td><a href="/x/Board-Agenda-Packet-October-22-2026.pdf">Agenda</a></td></tr>
          </table></td></tr></table>"""
        got = sorted(m["date"] for m in nctd.parse_meetings(html))
        self.assertEqual(got, ["01/21/2027", "10/22/2026"])


if __name__ == "__main__":
    unittest.main()
