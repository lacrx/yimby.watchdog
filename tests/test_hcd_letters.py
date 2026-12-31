"""scrapers/hcd_letters.py: decoding the dashboard's compressed rows, and its loud failures."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scrapers"))
import hcd_letters  # noqa: E402

S = [{"N": "G0", "T": 1, "DN": "D0"}, {"N": "G1", "T": 7}, {"N": "G2", "T": 1, "DN": "D1"},
     {"N": "G3", "T": 1, "DN": "D2"}, {"N": "G4", "T": 1, "DN": "D3"},
     {"N": "G5", "T": 1, "DN": "D4"}, {"N": "G6", "T": 1, "DN": "D5"},
     {"N": "M0", "T": 1, "DN": "D6"}]


def payload(rows, dicts):
    return {"results": [{"result": {"data": {"dsr": {"DS": [
        {"PH": [{"DM0": rows}], "ValueDicts": dicts}]}}}}]}


# Shapes taken from the live response of 2026-12-30: row 2 repeats columns 3 and 4
# (R=24) and has no PDF (Ø=128), as San Diego's SB 79 letter does.
LIVE = payload(
    [{"S": S, "C": [0, 1798070400000, 0, 0, 0, 0, 0, 0]},
     {"C": [1, 1797379200000, 1, 1, 1], "R": 24, "Ø": 128}],
    {"D0": ["HAU0003793", "HAU0003745"], "D1": ["Los Angeles", "San Diego"],
     "D2": ["SB 79"], "D3": ["Findings Letter"],
     "D4": ["Los Angeles letter", "Contact HCD for a copy"],
     "D5": ["CSTASK0028371", "CSTASK0028296"],
     "D6": ["https://calhcd.service-now.com/x"]})


class Decode(unittest.TestCase):
    def test_repeat_null_and_dictionaries(self):
        a, b = hcd_letters.decode(LIVE)
        self.assertEqual(a["date"], "2026-12-24")
        self.assertEqual(a["url"], "https://calhcd.service-now.com/x")
        self.assertEqual((b["case"], b["date"], b["jurisdiction"]),
                         ("HAU0003745", "2026-12-16", "San Diego"))
        self.assertEqual((b["law"], b["type"]), ("SB 79", "Findings Letter"))  # repeated
        self.assertEqual(b["task"], "CSTASK0028296")
        self.assertIsNone(b["url"])

    def test_changed_shape_raises(self):
        with self.assertRaises(ValueError):
            hcd_letters.decode({"results": []})
        with self.assertRaises(ValueError):
            hcd_letters.decode(payload([{"S": S[:5], "C": [0]}], {}))


class Fetch(unittest.TestCase):
    def test_empty_dashboard_is_a_failure(self):
        args = mock.Mock(dry_run=True)
        with mock.patch.object(hcd_letters, "query", return_value=payload([], {})), \
                mock.patch.object(hcd_letters, "log_failure") as logged:
            self.assertEqual(hcd_letters.cmd_fetch(args), 3)
        logged.assert_called_once()

    def test_significant(self):
        def letter(kind, law):
            return {"type": kind, "law": law}
        self.assertTrue(hcd_letters.significant(letter(
            "SB 79 Ordinance/Alternative Plan Findings Letter",
            "Transit Oriented Development Zones (SB 79 of 2025)")))
        self.assertTrue(hcd_letters.significant(letter("Notice of Violation", "Housing Element Law")))
        self.assertTrue(hcd_letters.significant(letter("Technical Assistance Letter", "Density Bonus Law")))
        # One template sent to many cities: PDF kept, not in the feed.
        self.assertFalse(hcd_letters.significant(letter(
            "Technical Assistance Letter - Repeal Request", "Accessory Dwelling Unit Law")))
        self.assertFalse(hcd_letters.significant(letter(
            "Ordinance Findings Letter", "Accessory Dwelling Unit Law")))
        self.assertFalse(hcd_letters.significant(letter("Letter of Inquiry", "Housing Element Law")))

    def test_watched_names(self):
        agencies = {"vista": {"name": "City of Vista"}, "sdcounty": {"name": "County of San Diego"},
                    "sandag": {"name": "SANDAG"}}
        with mock.patch.object(hcd_letters, "load_agencies", return_value=agencies):
            self.assertEqual(hcd_letters.watched_jurisdictions(), {"Vista", "San Diego County"})


if __name__ == "__main__":
    unittest.main()
