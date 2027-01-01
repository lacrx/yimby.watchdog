"""San Diego coverage: OnBase, Planning Commission, permits, cold ordering, clip joins."""
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scrapers"))
sys.path.insert(0, str(ROOT / "transforms"))
sys.path.insert(0, str(ROOT))
import onbase
import sd_permits
import sd_planning

SEARCH = """
<div class="row"><div class="two columns"><p class="date"><strong>01/27/2026</strong></p></div>
<div class="ten columns"><div class="row">
<div class="six columns"><p>Tuesday Agenda, Results Summary, and Minutes</p></div>
<div class="six columns"><p>
<a class="btn" href="/x/Meetings/ViewMeeting?id=6828&amp;doctype=1" id="lnkMeetingAgenda_6828"
 title="View Agenda for Tuesday Agenda, Results Summary, and Minutes City Council on 1/27/2026 10:00:00 AM">Agenda</a>
<a class="btn" href="/x/Meetings/ViewMeeting?id=6828&amp;doctype=3" id="lnkMeetingSummary_6828"
 title="View Results Summary for Tuesday Agenda, Results Summary, and Minutes City Council on 1/27/2026 10:00:00 AM">Summary</a>
<a class="btn" href="/x/Meetings/ViewMeeting?id=6828&amp;doctype=2" id="lnkMinutes_6828"
 title="View Minutes for Tuesday Agenda, Results Summary, and Minutes City Council on 1/27/2026 10:00:00 AM">Minutes</a>
<a class="btn" href="/x" id="lnkMeetingAgendaDoc_6828" title="Download">pdf</a>
</p></div></div></div></div>
"""

ITEM = """<h2>Supporting Documents</h2>
<a href="/c/Documents/DownloadFile/Staff%20Report.pdf?documentType=1&amp;meetingId=7225&amp;itemId=266647&amp;publishId=1138011&amp;isSection=False&amp;isAttachment=True">Staff Report for -  ()</a>
<a href="/c/Documents/DownloadFile/Final.pdf?documentType=1&amp;meetingId=7225&amp;itemId=266647&amp;publishId=1138013&amp;isSection=False&amp;isAttachment=True">Final Approval Log (Published)</a>
"""

PC = """<div class="field--name-body"><a href="/a.pdf">menu</a></div>
<div class="field--name-body"><h2>2010</h2>
<p><a href="/sites/default/files/agenda100521.pdf">May 21</a></p>
<p><strong>June 3, 2010</strong></p><ul>
<li><a href="/r1.pdf">PC-10-001 Some Project</a></li>
<li><a href="/c.pdf">Public Comment Attachment</a></li></ul>
<h3>December 16,2021</h3><ul><li><a href="/r2.pdf">PC-21-052 Healthcare</a></li></ul>
</div>"""


class OnBaseTest(unittest.TestCase):
    def test_parse_search(self):
        (m,) = onbase.parse_search(SEARCH)
        self.assertEqual(m["id"], "6828")
        self.assertEqual(m["date"], "2026-01-27")
        self.assertEqual(m["time"], "10:00 AM")
        self.assertEqual(m["body"], "City Council")
        self.assertEqual(m["name"], "Tuesday Agenda, Results Summary, and Minutes")
        self.assertEqual(m["docs"], ["agenda", "summary", "minutes"])

    def test_attachments_skip_routing_sheet(self):
        self.assertEqual(onbase.parse_attachments(ITEM), [("1138011", "Staff Report for -  ()")])
        self.assertEqual(onbase.parse_items('loadAgendaItem(5) x loadAgendaItem(7) loadAgendaItem(5)'),
                         ["5", "7"])

    def test_months_back(self):
        got = list(onbase.months_back(date(2026, 2, 10), date(2025, 12, 1)))
        self.assertEqual(got[0], (date(2026, 2, 1), date(2026, 2, 28)))
        self.assertEqual(got[-1], (date(2025, 12, 1), date(2025, 12, 31)))
        self.assertEqual(len(got), 3)

    def test_committee_clip_match(self):
        clip = {"body": "Special Land Use and Housing Committee"}
        cands = [("obcm-1", {"body": "Land Use and Housing Committee"}),
                 ("obcm-2", {"body": "Rules Committee"})]
        self.assertEqual(onbase.match_committee(clip, cands), "obcm-1")
        self.assertIsNone(onbase.match_committee({"body": "Audit"}, cands))


class PlanningTest(unittest.TestCase):
    def test_parse_page(self):
        rows = sd_planning.parse_page(PC, "agenda", "https://www.sandiego.gov/x/")
        self.assertEqual([(d, u.rsplit("/", 1)[-1]) for d, u, _ in rows],
                         [("2010-05-21", "agenda100521.pdf"), ("2010-06-03", "r1.pdf"),
                          ("2021-12-16", "r2.pdf")])


    def test_fetch_honours_history_start(self):
        import tempfile
        from unittest import mock
        page = mock.Mock(text=PC)
        page.raise_for_status = lambda: None
        sess = mock.Mock(headers={})
        sess.get.return_value = page
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(sd_planning, "agency_data_dir", lambda s: Path(d)), \
                mock.patch.object(sd_planning.http, "session", lambda: sess), \
                mock.patch.object(sd_planning, "download_pdf", return_value=False) as dl:
            sd_planning.fetch("san_diego", {}, float("inf"), "2020-01-01")
            urls = {c.args[0].rsplit("/", 1)[-1] for c in dl.call_args_list}
        self.assertEqual(urls, {"r2.pdf"})


class PermitsTest(unittest.TestCase):
    def test_housing_type(self):
        self.assertEqual(sd_permits.housing_type("Building Permit", 40, 0), "BLD MULTI FAMILY")
        self.assertEqual(sd_permits.housing_type("Combination Building Permit", 1, 1), "BLD SFD OR DUPLEX")
        self.assertEqual(sd_permits.housing_type("Combination Building Permit", 0, 1), "BLD ACCESSORY DWELLING")
        self.assertIsNone(sd_permits.housing_type("Building Permit", 0, 0))
        self.assertIsNone(sd_permits.housing_type("Coastal Development", 5, 0))

    def test_parse_csv(self):
        csv = ('"APPROVAL_ID","APPROVAL_TYPE","APPROVAL_CREATE_DATE","APPROVAL_DU_LOW",'
               '"APPROVAL_DU_ABOVE_MODERATE","APPROVAL_ADU_TOTAL"\n'
               '"1","Building Permit","2026-03-02","2","10",""\n')
        (r,) = sd_permits.parse_csv(csv)
        self.assertEqual((r["type"], r["subtype"], r["units"], r["applied"]),
                         ("BLD MULTI FAMILY", "Building Permit", 12, "2026-03-02"))


class PermitsFetchTest(unittest.TestCase):
    def _fetch(self, today, year, status=403):
        from unittest import mock

        class FakeDate(date):
            @classmethod
            def today(cls):
                return today

        resp = mock.Mock(status_code=status)
        resp.raise_for_status.side_effect = RuntimeError(f"HTTP {status}")
        with mock.patch.object(sd_permits, "date", FakeDate), \
             mock.patch.object(sd_permits, "load_agencies", return_value={"x": {}}), \
             mock.patch.object(sd_permits.http, "get", return_value=resp), \
             mock.patch.object(sd_permits, "agency_data_dir") as d:
            result = sd_permits.fetch("x", year)
        d.assert_not_called()
        return result

    def test_new_year_file_not_published_yet_is_skipped(self):
        self.assertEqual(self._fetch(date(2027, 1, 1), 2027), 0)

    def test_missing_file_later_in_year_still_raises(self):
        with self.assertRaises(RuntimeError):
            self._fetch(date(2027, 6, 1), 2027)

    def test_missing_earlier_year_still_raises(self):
        with self.assertRaises(RuntimeError):
            self._fetch(date(2027, 1, 1), 2026)


class MergeTest(unittest.TestCase):
    def test_same_meeting_joins_clip(self):
        import meeting_merge as mm
        meetings = {
            "clip-1": ("san_diego", {"body": "Tuesday Agenda", "date": "01/27/2026",
                                     "same_meeting": "obcc-6828"}),
            "obcc-6828": ("san_diego", {"body": "City Council", "date": "01/27/2026"}),
        }
        ids = mm.canonical_ids(meetings)
        self.assertEqual(ids["clip-1"], ids["obcc-6828"])


if __name__ == "__main__":
    unittest.main()
