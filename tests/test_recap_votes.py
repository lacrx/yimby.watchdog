#!/usr/bin/env python3
"""A vote recounted from an earlier meeting is not merged as this meeting's vote.

Seen 2026-12: a Feb 2026 Coastal Commission packet reprinted Oceanside's 2023
density-cap resolution, and the 3-2 vote reached the 2026 digest and summary.

    python3 -m unittest discover -s tests -v
"""

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from transforms.meeting_merge import is_recap_vote, merge_records  # noqa: E402

RECAP = {"item_id": "r1", "item": "Resolution 23-R0718-1: Amend LCP to establish 86 du/acre",
         "result": "approved 3-2", "yes": ["Keim", "Joyce", "Robinson"], "no": ["Sanchez", "Weiss"]}
CURRENT = {"item_id": "item-31", "item": "CCC amended text clarifying downtown cap is a target",
           "result": "approved 5-0", "yes": ["Weiss"], "no": []}


class RecapVotes(unittest.TestCase):
    def test_old_numbered_resolution_is_recap(self):
        self.assertTrue(is_recap_vote(RECAP, "2026-02-05"))
        self.assertTrue(is_recap_vote({"item": "Resolution No. 2019-253 appointing X"}, "2021-11-16"))
        # OCR zero for the letter O.
        self.assertTrue(is_recap_vote({"item": "Ordinance 23-0R0749-1: Amend Article 12"}, "2026-02-05"))

    def test_recent_numbered_resolution_is_not(self):
        # Adopted last year and voted on now: a real vote, e.g. an amendment.
        self.assertFalse(is_recap_vote({"item": "Resolution No. 2025-14 amending fees"}, "2026-03-01"))
        self.assertFalse(is_recap_vote(CURRENT, "2026-06-03"))

    def test_explicit_meeting_date_wins(self):
        self.assertTrue(is_recap_vote({"item": "Approve X", "meeting_date": "2023-11-01"}, "2026-02-05"))
        self.assertFalse(is_recap_vote({"item": "Approve X", "meeting_date": "2026-02-05"}, "2026-02-05"))

    def test_merge_drops_recap_vote_and_its_positions(self):
        rec = {"date": "2026-02-05", "_file": "ccc-2026-02-x.json", "votes": [RECAP, CURRENT],
               "council_positions": [{"item_id": "r1", "member": "Keim", "action": "voted yes"},
                                     {"item_id": "item-31", "member": "Weiss", "action": "voted yes"}]}
        merged = merge_records("m1", [rec])
        self.assertEqual([v["item_id"] for v in merged["votes"]], ["item-31"])
        self.assertEqual([p["member"] for p in merged["council_positions"]], ["Weiss"])

    def test_all_recap_record_drops_unlinked_positions(self):
        # The Feb 2026 CCC packet: positions carry no item_id, every vote is a recap.
        rec = {"date": "2026-02-05", "_file": "ccc-2026-02-x.json", "votes": [RECAP],
               "council_positions": [{"member": "Keim", "stance": "anti_housing"}]}
        merged = merge_records("m1", [rec])
        self.assertEqual(merged["votes"], [])
        self.assertEqual(merged["council_positions"], [])


if __name__ == "__main__":
    unittest.main()
