"""San Diego community planning groups: index, own-site parsers, kinds and the date window."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scrapers"))
sys.path.insert(0, str(ROOT))
import sd_cpg

INDEX = """
<a href="https://www.sandiego.gov/planning/community-plans/downtown/planning-group">Downtown</a>
<a href="/planning/community/profiles/encanto/agendas">Chollas Valley</a>
<a href="/planning/community/profiles/kensington-talmadge/agendas">Kensington-Talmadge</a>
<a href="/planning/community/profiles/encanto/agendas">Chollas Valley</a>
<a href="/planning/community-plans/cpg/bylaws">Community Bylaws</a>
"""

PB = """
<a href="https://www.PBplanning.org/wp-content/uploads/PBPG-DraftMinutes-2_11_2026.pdf">PBPG-DraftMinutes-2_11_2026</a>
<a href="https://www.PBplanning.org/wp-content/uploads/PBPG-DraftMinutes-2_11_2026.pdf">Download</a>
<a href="https://www.PBplanning.org/wp-content/uploads/PBPG-Minutes-August-11-2020.pdf">PBPG Minutes August 11, 2021</a>
<a href="https://www.PBplanning.org/wp-content/uploads/PBPG-Agenda-10-12-22.pdf">PBPG-Agenda-10-12-22</a>
<a href="https://www.PBplanning.org/meet-the-board/">Meet the Board</a>
"""

PCPB = """
<a href="agendas/261015Board_Agenda.pdf">Agenda</a>
<a href="agendas/261015BoardMins.pdf">Minutes</a>
<a href="agendas/261015Board_LUH_Letter_MidwayRising.pdf">Letter</a>
<a href="http://pcpb.net/agendas/180118boardagenda.pdf">Agenda</a>
<a href="news/200709plannersopposestatemandates.pdf">News</a>
"""


class IndexTest(unittest.TestCase):
    def test_groups_once_each_and_not_other_pages(self):
        got = sd_cpg.parse_index(INDEX)
        self.assertEqual([g[0] for g in got], ["downtown", "encanto", "kensingtontalmadge"])
        self.assertEqual(got[1][1], "Chollas Valley")


class OwnSiteTest(unittest.TestCase):
    def test_pacific_beach_link_text_date_wins_over_file_name(self):
        got = sd_cpg.parse_pacific_beach(PB, "https://www.pbplanning.org/upcoming-events/minutes/")
        dates = [r[0] for r in got]
        self.assertEqual(dates, ["2026-02-11", "2021-08-11", "2022-10-12"])

    def test_peninsula_yymmdd_under_agendas_only(self):
        got = sd_cpg.parse_peninsula(PCPB)
        self.assertEqual(len(got), 4)
        self.assertEqual(got[0], ("2026-10-15", "https://pcpb.net/agendas/261015Board_Agenda.pdf",
                                  "261015Board_Agenda"))
        self.assertEqual(got[3][0], "2018-01-18")


class KindAndWindowTest(unittest.TestCase):
    def test_kind(self):
        self.assertEqual(sd_cpg.kind_of("261015BoardMins"), "minutes")
        self.assertEqual(sd_cpg.kind_of("March 4, 2024 Minutes"), "minutes")
        self.assertEqual(sd_cpg.kind_of("PBPG-Agenda-10-12-22"), "agenda")
        self.assertEqual(sd_cpg.kind_of("261015Board_LUH_Letter_MidwayRising"), "other")

    def test_minutes_reach_back_others_recent_notices_never(self):
        rows = [
            ("2021-05-01", "u1", "May 1, 2021 Minutes", "minutes"),
            ("2021-05-01", "u2", "May 1, 2021 Agenda", "agenda"),
            ("2026-12-01", "u3", "December 1, 2026", "agenda"),
            ("2026-12-16", "u4", "December 16, 2026 - Meeting Adjourned", "other"),
            ("2026-11-30", "u5", "November 30, 2026", "other"),
            ("2019-12-01", "u6", "December 1, 2019 Minutes", "minutes"),
        ]
        got = sd_cpg.select(rows, "2020-01-01", "2026-09-22")
        self.assertEqual([r[1] for r in got], ["u3", "u5", "u1"])


if __name__ == "__main__":
    unittest.main()
