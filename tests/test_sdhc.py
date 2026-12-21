import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scrapers"))
import sdhc  # noqa: E402

# Rows cut from sdhc.org's board meetings table (2026-12-21), one per shape.
PAGE = """<html><body><table class="table table-general table-meeting">
<tr><td>November 6, 2026 – Adjourned</td>
    <td><a href="https://sdhc.org/11062026-sdhc-board-adjourned/">Adjourned Meeting Notice</a></td><td></td></tr>
<tr><td>November 5, 2026 – Special Meeting</td>
    <td>Special Meeting <a href="https://sdhc.org/11052026-sdhc-special-meeting-agenda/">Agenda</a> /
        <a href="https://youtube.com/live/mhye2ReI2iM">Video</a></td><td></td></tr>
<tr><td></td><td>Approval of the September 11, 2026, Regular Meeting
    <a href="https://sdhc.org/9-11-2026-sdhc-regular-meeting-minutes/">Minutes</a></td><td>Approved 4-0</td></tr>
<tr><td></td><td>Item 101 <a href="https://sdhc.org/101-hcr26-062-designation-of-labor-negotiators-final/">HCR26-062</a>
    <a href="https://sdhc.org/101-designation-labor-negotiators/">Presentation</a></td>
    <td>Approved 4-0 <a href="https://sdhc.org/hc-2066-labor-negotiators/">Resolution</a></td></tr>
<tr><td></td><td><a href="https://sdhc.org/non-agenda-comments/">Non-Agenda Public Comments</a></td><td></td></tr>
<tr><td>November 5, 2026 – Audit Committee</td>
    <td><a href="https://sdhc.org/11-05-2026-sdhc-audit-committee-special-meeting-agenda/">Agenda</a></td><td></td></tr>
<tr><td></td><td><a href="https://sdhc.org/1-fy26-acfr-draft/">Fiscal Year 2026 Annual Report</a></td><td></td></tr>
</table></body></html>"""


class ParsePage(unittest.TestCase):
    def test_shapes(self):
        meetings, docs = sdhc.parse_page(PAGE)
        self.assertEqual(meetings, {"2026-11-06": {"adjourned": True},
                                    "2026-11-05": {"adjourned": False}})
        self.assertEqual([(d[0], d[1]) for d in docs], [
            ("2026-11-06", "agenda"),
            ("2026-11-05", "agenda"),
            ("2026-09-11", "minutes"),  # approved here, filed on the meeting it records
            ("2026-11-05", "report"),
            ("2026-11-05", "presentation"),
            ("2026-11-05", "resolution"),
        ])  # no video, no public comment, nothing from the committee

    def test_no_table_is_empty(self):
        self.assertEqual(sdhc.parse_page("<html><body>Just a moment...</body></html>"), ({}, []))


if __name__ == "__main__":
    unittest.main()
