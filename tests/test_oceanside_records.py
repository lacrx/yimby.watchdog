"""Records-site commission documents join the right meeting, once."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scrapers"))
import oceanside_records as r

PAGE = (
    '<table><tr class=""><td style="width:80%;">Planning Commission Agenda | '
    '12-15-25 PC Agenda Cancelled</td><td style="width:20%;">'
    '<a href="/civica/filebank/blobdload.asp?blobid=63243" target="_blank">12/15/2025</a></td></tr>'
    '<tr class=""><td style="width:80%;">Planning Commission Minutes | 10-27-25 PC Minutes Draft</td>'
    '<td style="width:20%;"><a href="/civica/filebank/blobdload.asp?blobid=63199" '
    'target="_blank">10/27/2025</a></td></tr></table>')


class RecordsTest(unittest.TestCase):
    def test_parse_search(self):
        rows = r.parse_search(PAGE)
        self.assertEqual(len(rows), 2)
        title, url, blobid, iso = rows[1]
        self.assertEqual(blobid, "63199")
        self.assertEqual(iso, "2025-10-27")
        self.assertEqual(url, r.BASE + "/civica/filebank/blobdload.asp?blobid=63199")
        self.assertTrue(r.is_cancelled(rows[0][0]))
        self.assertFalse(r.is_cancelled(title))

    def test_joins_legistar_meeting_else_new_id(self):
        index = {("planning commission", "2023-01-09"): "1088123"}
        self.assertEqual(r.meeting_id_for("Planning Commission", "2023-01-09", index), "1088123")
        self.assertEqual(r.meeting_id_for("Planning Commission", "2025-10-27", index),
                         "osr-planning-commission-20251027")


    def test_records_failure_is_its_own_phase(self):
        """A records-site outage is logged under its own platform, not raised into the
        Legistar fetch phase."""
        from unittest import mock
        import oceanside
        boom = mock.Mock(side_effect=TimeoutError("timed out"))
        with mock.patch.object(r, "fetch", boom), \
                mock.patch.object(oceanside.civic_utils, "log_failure") as logged:
            self.assertFalse(oceanside.fetch_records(1, {}))
        agency, phase = logged.call_args.args
        self.assertEqual((agency, phase), ("oceanside", "City of Oceanside records site fetch"))
        self.assertEqual(logged.call_args.kwargs["platform"], "civica")
        with mock.patch.object(r, "fetch"):
            self.assertTrue(oceanside.fetch_records(1, {}))

    def test_meeting_date_from_title(self):
        self.assertEqual(r.meeting_date("PC Agenda | 09-25-23 PC Agenda", "2023-09-20"), "2023-09-25")
        self.assertEqual(r.meeting_date("PC Minutes | PC Minutes 11-21-22", "2023-01-09"), "2022-11-21")
        self.assertEqual(r.meeting_date("PC Agenda | 04-11-2022 PC AGENDA", "2022-04-06"), "2022-04-11")
        self.assertEqual(r.meeting_date("PC Minutes | 12-09-29 PC Min", "2019-12-09"), "2019-12-09")
        self.assertEqual(r.meeting_date("PC Minutes | PC mins", "2019-12-09"), "2019-12-09")
        self.assertEqual(r.meeting_date("SR PC 4.01_ 13-40-23", "2023-01-09"), "2023-01-09")

    def test_skips_kinds_legistar_already_has(self):
        names = {"1088123-agenda.pdf", "1088123-6869254-Staff_Report.pdf"}
        self.assertTrue(r.legistar_has("1088123", "agenda", names))
        self.assertFalse(r.legistar_has("1088123", "minutes", names))
        self.assertTrue(r.legistar_has("1088123", "staff-report", names))
        self.assertFalse(r.legistar_has("osr-planning-commission-20251027", "agenda", names))


if __name__ == "__main__":
    unittest.main()
