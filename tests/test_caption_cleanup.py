"""Automatic-caption repairs: names after a title, and vote counts after "motion approved".

    python3 -m unittest discover -s tests -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from transforms import caption_cleanup as cc  # noqa: E402

FIGURES = {
    "figueroa": {"full_name": "Jaime \"Jimmy\" Figueroa", "agency_group": "oceanside-council"},
    "keim": {"full_name": "Peter Keim", "agency_group": "oceanside-council"},
    "weiss": {"full_name": "Ryan Weiss", "agency_group": "oceanside-council"},
    "balma": {"full_name": "Louise Balma", "agency_group": "oceanside-planning"},
    "vargas": {"full_name": "Nora Vargas", "agency_group": "sd-county"},
}


class Roster(unittest.TestCase):
    def test_agency_groups(self):
        self.assertEqual(cc.roster(FIGURES, "oceanside"),
                         {"commission": ["Balma"], "council": ["Figueroa", "Keim", "Weiss"]})
        self.assertEqual(cc.roster(FIGURES, "carlsbad"), {})
        self.assertEqual(cc.roster(FIGURES, None), {})


class Names(unittest.TestCase):
    names = cc.roster(FIGURES, "oceanside")

    def test_title_picks_the_board(self):
        # Planning commissioner Balma is captioned "Obama"; a council title never matches her.
        self.assertEqual(cc.fix_names("commissioner obama indicated", self.names), "commissioner Balma indicated")
        self.assertEqual(cc.fix_names("council member obama", self.names), "council member obama")

    def test_possessive_kept(self):
        self.assertEqual(cc.fix_names("council member weiss's motion", self.names), "council member weiss's motion")
        self.assertEqual(cc.fix_names("council member figureroa's motion", self.names),
                         "council member Figueroa's motion")

    def test_garbled_name_after_title(self):
        self.assertEqual(cc.fix_names("council member figureroa um", self.names), "council member Figueroa um")
        self.assertEqual(cc.fix_names("Deputy Mayor kim, thank you", self.names), "Deputy Mayor Keim, thank you")

    def test_same_consonant_shape(self):
        # Under MIN_RATIO by spelling, but the one council name shaped "km" or "ws".
        for said in ["Akeem", "kime", "kaim", "kyme"]:
            self.assertEqual(cc.fix_names(f"Deputy Mayor {said} and", self.names),
                             "Deputy Mayor Keim and")
        self.assertEqual(cc.fix_names("council member wishes", self.names), "council member Weiss")
        # A shape no name has, or a one-letter shape, is left alone.
        self.assertEqual(cc.fix_names("council member Delgado", self.names), "council member Delgado")
        self.assertEqual(cc.fix_names("council member ohio", self.names), "council member ohio")

    def test_left_alone(self):
        for t in ["Mayor is here", "council member not", "we did not vote", "kim said",
                  "council member Weiss", "Commissioner Delgado", "thank you Mr Kim"]:
            self.assertEqual(cc.fix_names(t, self.names), t)


class Votes(unittest.TestCase):
    def test_garbled_counts(self):
        cases = {
            "motion approved 5 Z thank you": "motion approved 5-0 thank you",
            "motion approved five zero": "motion approved 5-0",
            "Motion approved 5.0 thank": "Motion approved 5-0 thank",
            "motion approved 50. thank": "motion approved 5-0. thank",
            "motion approve 4 1 and": "motion approve 4-1 and",
            "motion passes 3 2 Robinson": "motion passes 3-2 Robinson",
        }
        for raw, want in cases.items():
            self.assertEqual(cc.fix_votes(raw), want, raw)

    def test_ambiguous_or_fine_left_alone(self):
        for t in ["motion approved 401 Sanchez", "Motion approved 5-0", "motion approved unanimously",
                  "motion approved for one year", "motion approved 2 5"]:
            self.assertEqual(cc.fix_votes(t), t)


class IsCaption(unittest.TestCase):
    def test_only_fetched_captions(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "captions-state.json"
            p.write_text(json.dumps({"a": {"status": "ok"}, "b": {"status": "none"}}))
            self.assertTrue(cc.is_caption("a", p))
            self.assertFalse(cc.is_caption("b", p))
            self.assertFalse(cc.is_caption("whisper-made", p))
            self.assertFalse(cc.is_caption("a", Path(d) / "missing.json"))


if __name__ == "__main__":
    unittest.main()
