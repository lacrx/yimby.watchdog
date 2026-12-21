import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scrapers"))
import onbase  # noqa: E402


class ItemsQueue(unittest.TestCase):
    def test_newest_first_skips_done_and_old(self):
        state = {"meetings": {
            "obcc-1": {"date": "03/02/2024"},
            "obcm-2": {"date": "12/09/2026"},
            "obcc-3": {"date": "06/01/2025", "items_done": True},
            "obcc-4": {"date": "05/05/2019"},      # before attachments_since
            "clip-9": {"date": "12/10/2026"},      # not an OnBase meeting
        }}
        self.assertEqual(onbase.items_queue(state, {"obcc", "obcm"}, "2020-01-01"),
                         [("2026-12-09", "obcm", "2"), ("2024-03-02", "obcc", "1")])
