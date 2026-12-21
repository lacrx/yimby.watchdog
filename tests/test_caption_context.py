"""Context for reading caption transcripts, and reconciling heard votes with the clerk's.

    python3 -m unittest discover -s tests -v
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from transforms import caption_cleanup as cc  # noqa: E402
from transforms import caption_context as cx  # noqa: E402
from transforms.meeting_merge import reconcile_votes  # noqa: E402

OCEANSIDE = """
   21. City Council:   Staff recommends that the City Council approve 26-1423
                       a contract with Dokken Engineering for the
                       Coastal Rail Trail.

   22. City Council:   Staff recommends that the City Council approve the 26-1343
                       Housing Commission's Biennial Work Plan.
"""
SAN_DIEGO = "Item 202:\nTax Equity and Fiscal Responsibility Act (TEFRA) Resolution for 73rd Street Apartments.\n"


class Agenda(unittest.TestCase):
    def test_wrapped_items_joined(self):
        self.assertEqual(cx.agenda_items(OCEANSIDE), [
            "21. approve a contract with Dokken Engineering for the Coastal Rail Trail.",
            "22. approve the Housing Commission's Biennial Work Plan.",
        ])

    def test_san_diego_form(self):
        self.assertEqual(cx.agenda_items(SAN_DIEGO)[0][:30], "202. Tax Equity and Fiscal Res")

    def test_context_finds_own_agenda(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "m1-agenda.txt").write_text(OCEANSIDE)
            (Path(d) / "m2-agenda.txt").write_text(SAN_DIEGO)
            figs = {"j": {"full_name": "Eric Joyce", "title": "Deputy Mayor", "terms": "2022-present",
                          "agency_group": "oceanside-council"}}
            c = cx.context("m1", "oceanside", d, figs)
            self.assertEqual(len(c["agenda_items"]), 2)
            self.assertEqual(c["officials"], ["Eric Joyce: Deputy Mayor (2022-present) [council]"])
            self.assertNotIn("agenda_items", cx.context("m3", "oceanside", d, {}))


class ForZero(unittest.TestCase):
    def test_for_zero(self):
        self.assertEqual(cc.fix_votes("Motion approved for zero. All right"), "Motion approved 4-0. All right")
        self.assertEqual(cc.fix_votes("motion approved for one year"), "motion approved for one year")


def vote(item, result, item_id=None):
    return {"item_id": item_id, "item": item, "result": result, "yes": [], "no": [], "abstain": []}


class Seated(unittest.TestCase):
    def test_name_not_on_body_then_is_flagged(self):
        import datetime as dt
        from transforms.meeting_merge import seated
        index = {("Encinitas", "City Council"): [
            (dt.date(2026, m, 1), {"ehlers", "lyndes", "shaffer"}) for m in (9, 10, 11)]}
        roster = seated(index, "Encinitas", ["City Council"], "2026-12-09")
        v = {**vote("Consent calendar", "approved 3-0"), "yes": ["Ehlers", "Lyons", "Lefkowitz"]}
        # A public speaker (Lefkowitz) and a misheard member ("Lyons" for Lyndes) are both flagged.
        extra = reconcile_votes([], [v], roster=roster)
        self.assertEqual(extra[0]["_unverified"], ["not seated then: lefkowitz, lyons"])
        # Too few minutes nearby: no roster, no flag.
        self.assertIsNone(seated(index, "Encinitas", ["City Council"], "2028-01-01"))


class Reconcile(unittest.TestCase):
    def test_heard_vote_confirms_clerk(self):
        clerk = [vote("Consent Calendar Items 5-10, 12-17", "approved 5-0"),
                 vote("Amendment 4 to PSA with Dokken Engineering for Coastal Rail Trail", "approved 5-0")]
        heard = [vote("Consent calendar items 5 through 17", "approved 5-0", "consent-5-17"),
                 vote("Approval of amendment four with Dawkin Engineering, coastal rail trail", "approved 5-0", "item-11")]
        self.assertEqual(reconcile_votes(clerk, heard), [])
        self.assertEqual([c["_heard"] for c in clerk], ["agrees", "agrees"])

    def test_different_count_is_marked_not_added(self):
        clerk = [vote("Item 22: Housing Commission work plan", "approved 4-1", "item-22")]
        self.assertEqual(reconcile_votes(clerk, [vote("Work plan", "approved 4-0", "item-22")]), [])
        self.assertEqual(clerk[0]["_heard"], "says 4-0")

    def test_agreeing_pair_wins_over_a_stray_match(self):
        # Seen in Oceanside 2026-06-17: "the item just before Item 22" (5-0) came first.
        clerk = [vote("Item 22: Housing Commission work plan", "approved 4-1")]
        extra = reconcile_votes(clerk, [vote("Unidentified item approved before Item 22", "approved 5-0"),
                                        vote("Housing Commission work plan", "approved 4-1", "item-22")])
        self.assertEqual(clerk[0]["_heard"], "agrees")
        self.assertEqual([v["result"] for v in extra], ["approved 5-0"])

    def test_abstentions_heard_as_noes_agree(self):
        clerk = [vote("Approval of minutes", "approved 5-0-2", "item-3"),
                 vote("Item 4: Coastal permit", "approved 3-0-3", "item-4")]
        reconcile_votes(clerk, [vote("Minutes", "approved 5-2", "item-3"),
                                vote("Coastal permit", "approved 3-1", "item-4")])
        self.assertEqual([c["_heard"] for c in clerk], ["agrees", "agrees"])

    def test_abstain_and_absent_share_the_third_number(self):
        # Oceanside PC 2025-08-11: minutes "5-0-2" (1 abstain, 1 absent); chair said "five yes, one abstain".
        clerk = [vote("Approval of minutes", "approved 5-0-2", "item-3"),
                 vote("Item 5: nomination", "approved 6-0-1", "item-5")]
        reconcile_votes(clerk, [vote("Minutes", "approved 5-1", "item-3"),
                                vote("Nomination", "approved 5-0-1", "item-5")])
        self.assertEqual([c["_heard"] for c in clerk], ["agrees", "says 5-0"])

    def test_amendment_pairs_by_count(self):
        clerk = [vote("Item 16: Approve plan", "approved 5-0", "item-16"),
                 vote("Item 16 amended motion", "denied 2-3", "item-16-amend")]
        reconcile_votes(clerk, [vote("Item 16 amendment", "failed 2-3", "item-16"),
                                vote("Item 16", "approved 5-0", "item-16")])
        self.assertEqual([c["_heard"] for c in clerk], ["agrees", "agrees"])

    def test_unmatched_heard_vote_kept_with_reasons(self):
        clerk = [vote("Item 3: minutes", "approved 5-0", "item-3")]
        extra = reconcile_votes(clerk, [vote("Item 9: parking ordinance", "approved 6-1", "item-9"),
                                        vote("Item 12: lease", "approved 1-4", "item-12")])
        self.assertEqual(extra[0]["_unverified"], ["not in minutes", "count exceeds members voting"])
        self.assertEqual(extra[1]["_unverified"], ["not in minutes", "result contradicts count"])

    def test_no_minutes_keeps_plain_heard_votes(self):
        extra = reconcile_votes([], [vote("Item 9", "approved 5-0")])
        self.assertNotIn("_unverified", extra[0])
        # Votes from an agenda packet are not minutes: no "not in minutes".
        extra = reconcile_votes([vote("Item 3", "approved 5-0", "item-3")],
                                [vote("Item 9", "approved 5-0", "item-9")], has_minutes=False)
        self.assertNotIn("_unverified", extra[0])

    def test_merge_keeps_one_copy(self):
        from transforms.meeting_merge import merge_records
        base = {"date": "2023-09-27", "body": "City Council", "agency": "Oceanside"}
        minutes = {**base, "doc_type": "minutes", "_file": "m-minutes.json",
                   "votes": [vote("Item 11: Dokken Engineering amendment", "approved 5-0", "item-11")]}
        heard = {**base, "doc_type": "transcript", "_source_type": "transcript", "_file": "m-transcript.json",
                 "votes": [vote("Item 11: Dawkin Engineering amendment", "approved 5-0", "item-11a"),
                           vote("Item 30: future agenda request", "approved 3-2", "item-30")]}
        m = merge_records("m", [minutes, heard])
        self.assertEqual([(v["item_id"], v.get("_heard"), v.get("_unverified")) for v in m["votes"]],
                         [("item-11", "agrees", None), ("item-30", None, ["not in minutes"])])


if __name__ == "__main__":
    unittest.main()
