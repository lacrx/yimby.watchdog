"""Extracted facts are checked against the document they came from.

Seen 2026-12: a sample of 1,380 records had quotes absent from their source,
unit counts not in the text, and descriptions written in as voter names
("5 unnamed members present voted yes").

    python3 -m unittest discover -s tests -v
"""

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from transforms import fact_check as fc

TEXT = """CITY COUNCIL MINUTES
Motion by Councilmember O\u2019Hara, seconded by San Antonio, to approve the
Marja Acres project with 248 townhomes and 1,250 square feet of retail.
Mayor Blackburn said: "We need homes our kids can afford to live in."
Approved 4-1 (Burkholder no).
"""


class Check(unittest.TestCase):
    def rec(self, **kw):
        base = {"key_quotes": [], "council_positions": [], "votes": [], "housing_items": []}
        base.update(kw)
        return base

    def test_quotes(self):
        r = self.rec(key_quotes=[
            "We need homes our kids can afford to live in. — Mayor Blackburn",
            "Housing is the most pressing need in the whole city today.",
        ])
        s = fc.check_record(r, TEXT)
        self.assertEqual(len(r["key_quotes"]), 1)
        self.assertEqual(len(r["key_quotes_unverified"]), 1)
        self.assertEqual((s["quotes"], s["quotes_failed"]), (2, 1))

    def test_quote_split_by_a_second_column(self):
        text = "the city should also  | Table 3 count 12\ncontinue to build relationships  | 14 1\nwith housing providers"
        self.assertTrue(fc.quote_found(
            "The city should also continue to build relationships with housing providers", " " + fc.norm(text) + " "))

    def test_names_and_tally(self):
        r = self.rec(votes=[
            {"result": "approved 4-1", "yes": ["Jim O'Hara", "San Antonio"], "no": ["Burkholder"]},
            {"result": "approved 5-0", "yes": ["5 unnamed members present voted yes"], "no": []},
            {"result": "approved 2-0", "yes": ["Blackburn", "O'Hara", "San Antonio"], "no": []},
        ])
        fc.check_record(r, TEXT)
        self.assertNotIn("_unverified", r["votes"][0])
        self.assertEqual(r["votes"][1]["_unverified"], ["names"])
        self.assertEqual(r["votes"][2]["_unverified"], ["tally"])

    def test_positions(self):
        r = self.rec(council_positions=[{"member": "Blackburn"}, {"member": "Robert Dmochowsky"}])
        fc.check_record(r, TEXT)
        self.assertEqual([p["member"] for p in r["council_positions"]], ["Blackburn"])
        self.assertEqual(r["council_positions_unverified"][0]["member"], "Robert Dmochowsky")

    def test_units_flagged_not_dropped(self):
        r = self.rec(housing_items=[{"units": 248}, {"units": 1250}, {"units": 294}])
        fc.check_record(r, TEXT)
        self.assertEqual([h.get("_unverified") for h in r["housing_items"]],
                         [None, None, ["units"]])

    def test_recheck_starts_from_model_output(self):
        r = self.rec(key_quotes=["Housing is the most pressing need in the whole city today."])
        fc.check_record(r, TEXT)
        fc._restore(r)
        self.assertEqual(len(r["key_quotes"]), 1)
        self.assertNotIn("key_quotes_unverified", r)


class OddShapes(unittest.TestCase):
    def test_odd_fields_and_names(self):
        r = {"key_quotes": "one string", "council_positions": [{"member": None, "on": "x"}],
             "votes": [{"result": "approved 4-1", "yes": ["Blackburn (chair)"], "no": []},
                       {"result": "denied 3-1", "yes": ["Blackburn"], "no": ["Burkholder"]},
                       {"result": "continued to 2026-06-03", "yes": [], "no": []}],
             "housing_items": None}
        fc.check_record(r, TEXT)
        self.assertEqual(len(r["council_positions"]), 1)
        self.assertTrue(all("_unverified" not in v for v in r["votes"]))

    def test_single_quoted_and_made_up(self):
        t = " " + fc.norm(TEXT) + " "
        self.assertTrue(fc.quote_found("Mayor Blackburn: 'We need homes our kids can afford to live in.'", t))
        self.assertFalse(fc.quote_found("we need more homes in the city to approve", t))


if __name__ == "__main__":
    unittest.main()
