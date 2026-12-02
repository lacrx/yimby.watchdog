import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from transforms import fact_verify as fv

RECORD = {
    "date": "2025-10-07",
    "votes": [{"item": "Rezone 810 Mission Ave for housing", "result": "approved 4-1"},
              {"item": "Proclaim Arbor Day", "result": "approved 5-0"}],
    "housing_items": [{"units": 206, "description": "Mixed-use at 810 Mission Ave"},
                      {"units": None, "description": "Policy only"}],
}


class Facts(unittest.TestCase):
    def test_only_housing_votes_and_unit_counts(self):
        kinds = [(k, i) for k, i, _ in fv.facts_of(RECORD)]
        self.assertEqual(kinds, [("vote", 0), ("housing", 0)])

    def test_excerpt_finds_number_not_inside_a_bigger_one(self):
        raw = "x" * 5000 + " Project of 1,206 homes. " + "y" * 5000 + " The 206 units at Mission. " + "z" * 5000
        fl = [("housing", 0, {"units": 206, "description": ""})]
        text = fv.excerpt(raw, fl, window=30)
        self.assertIn("206 units at Mission", text)
        self.assertNotIn("1,206", text)

    def test_verdicts_mark_only_doubtful_facts(self):
        import copy
        r = copy.deepcopy(RECORD)
        fl = fv.facts_of(r)
        out = '{"facts": [{"n": 1, "verdict": "wrong_item", "reason": "vote was on item 5"},' \
              ' {"n": 2, "verdict": "supported", "reason": ""}, {"n": 9, "verdict": "supported"}]}'
        t = fv.apply_verdicts(r, fl, fv.parse_verdicts("Here: " + out, len(fl)))
        self.assertEqual(r["votes"][0]["_reader"], "wrong item: vote was on item 5")
        self.assertNotIn("_reader", r["housing_items"][0])
        self.assertEqual((t["wrong_item"], t["supported"]), (1, 1))
        self.assertEqual(r["reader_check"]["wrong_item"], 1)

    def test_no_json_raises(self):
        with self.assertRaises(ValueError):
            fv.parse_verdicts("I could not read it.", 2)


if __name__ == "__main__":
    unittest.main()
