import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scrapers"))
import sd_hearings  # noqa: E402
from civic_utils import load_json, save_json  # noqa: E402


class TitleDate(unittest.TestCase):
    def test_forms(self):
        for t, want in [("Planning Commission Meeting of November 5, 2026", "2026-11-05"),
                        ("Planning Commission Meeting of February 19,2026", "2026-02-19"),
                        ("Planning Commission Meeting of January  9, 2025", "2025-01-09"),
                        ("Planning Commission Meeting - September 25, 2025", "2025-09-25"),
                        ("Historical Resources Board Meeting Feb 27th, 2025", "2025-02-27"),
                        ("Historical Resources Board Meeting of November 21st  , 2024", "2024-11-21"),
                        ("Planning Commission Meeting for April 15th, 2021", "2021-04-15"),
                        ("Planning Commission 10-29-2020", "2020-10-29"),
                        ("SDHC Board Meeting - 11.5.26", "2026-11-05"),
                        ("SDHC Special Board Meeting - 4.17.20", "2020-04-17"),
                        ("Virtual Public Workshop on Preservation & Progress Package A", None)]:
            self.assertEqual(sd_hearings.title_date(t), want, t)


class Attach(unittest.TestCase):
    def test_joins_existing_row_and_creates_missing(self):
        with tempfile.TemporaryDirectory() as d:
            md = Path(d)
            (md / "sdpc-20261105").mkdir()
            save_json(md / "sdpc-20261105" / "meeting.json", {"id": "sdpc-20261105", "body": "Planning Commission",
                                                             "date": "11/05/2026", "agency": "san_diego"})
            videos = [("Pyp0M4xIa_U", "Planning Commission Meeting of November 5, 2026"),
                      ("aaaaaaaaaaa", "Planning Commission Meeting of October 15, 2026"),
                      ("bbbbbbbbbbb", "Planning Commission Meeting of March 1, 2019")]
            created, attached = sd_hearings.attach(md, "san_diego", "Planning Commission", "sdpc", videos, "2020-01-01")
            self.assertEqual((created, attached), (1, 2))
            m = load_json(md / "sdpc-20261105" / "meeting.json")
            self.assertEqual(m["video_url"], "https://www.youtube.com/watch?v=Pyp0M4xIa_U")
            self.assertEqual(m["date"], "11/05/2026")
            self.assertFalse((md / "sdpc-20190301").exists())
            keep = sd_hearings.PLAYLISTS["Housing Commission"][2]
            hc = [("ccccccccccc", "TEST SDHC Board Meeting - 11.3.26"),
                  ("ddddddddddd", "SDHC Audit Committee Meeting - 11.5.26"),
                  ("eeeeeeeeeee", "SDHC Board Meeting - 11.5.26")]
            self.assertEqual(sd_hearings.attach(md, "san_diego", "Housing Commission", "sdhc", hc,
                                                "2020-01-01", keep), (1, 1))
            self.assertTrue((md / "sdhc-20261105").exists())
            # Running again changes nothing.
            self.assertEqual(sd_hearings.attach(md, "san_diego", "Planning Commission", "sdpc", videos, "2020-01-01"), (0, 0))
