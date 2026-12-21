import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import burn_governor as bg
import config

# extract_structured reads config at import; CI has no config.local.yaml or SSM.
with mock.patch.object(config, "_load", return_value={}):
    from transforms import extract_structured as es

PT = bg.PT
# Friday 11:00 resets. A Tuesday 02:00 is 87 hours in, 81 hours to go.
RESET = datetime(2026, 12, 25, 11, 0, tzinfo=PT)


def at(day, hour):
    return datetime(2026, 12, day, hour, 0, tzinfo=PT)


class Decide(unittest.TestCase):
    def test_daytime_and_evening_never_burn(self):
        for h in (7, 10, 14, 19, 23, 0):
            go, why, _ = bg.decide(at(22, h), 5, RESET, 0)
            self.assertFalse(go, h)
            self.assertEqual(why, "outside the burn hours")

    def test_behind_pace_at_night_burns(self):
        # Tue 2 AM, 30% used: reserve 81/24*7+8 = 31.6, week room 33.4; pace line at
        # (87h+24h)/168h*95 = 62.8, pace room 32.8.
        go, why, rooms = bg.decide(at(22, 2), 30, RESET, 10)
        self.assertTrue(go)
        self.assertEqual(why, "night")
        self.assertAlmostEqual(rooms["week"], 33.4, places=1)

    def test_ahead_of_pace_holds_back(self):
        # Sat 3 AM, 16h into the week: the pace line is 95*(16+24)/168 = 22.6.
        go, why, _ = bg.decide(at(19, 3), 25, RESET, 0)
        self.assertFalse(go)
        self.assertIn("pace", why)

    def test_reserve_protects_his_remaining_days(self):
        # Mon 2 AM, 80% used: 105h left keeps 38.6% back, so no week room.
        go, why, _ = bg.decide(at(21, 2), 80, RESET, 0)
        self.assertFalse(go)
        self.assertIn("week", why)

    def test_window_cap(self):
        go, why, _ = bg.decide(at(22, 4), 30, RESET, 91)
        self.assertFalse(go)
        self.assertEqual(why, "no window room")

    def test_friday_morning_sweeps_to_a_small_margin(self):
        # Fri 8 AM, 85% used: 3h left. Night rules would keep 8.9% back; Friday keeps 3.
        go, why, rooms = bg.decide(at(25, 8), 85, RESET, 20)
        self.assertTrue(go)
        self.assertEqual(why, "friday")
        self.assertAlmostEqual(rooms["week"], 7.0)

    def test_friday_morning_window_is_capped_lower(self):
        go, why, _ = bg.decide(at(25, 8), 85, RESET, 50)
        self.assertFalse(go)

    def test_slot_end(self):
        self.assertEqual(bg.slot_minutes_left(at(22, 5).replace(minute=50)), 10)
        self.assertEqual(bg.slot_minutes_left(at(25, 10).replace(minute=30)), 30)

    def test_other_mornings_do_not_sweep(self):
        go, why, _ = bg.decide(at(24, 8), 50, RESET, 0)
        self.assertFalse(go)


class Usage(unittest.TestCase):
    def run_usage(self, rc, out):
        p = mock.Mock(returncode=rc, stdout=out, stderr="boom")
        with mock.patch.object(bg.subprocess, "run", return_value=p):
            return bg.read_usage()

    def test_reads_the_fields_it_needs(self):
        out = json.dumps({"seven_day": {"utilization": 31, "utilization_precise": 31.4,
                                        "resets_at": "2026-12-25T19:00:00+00:00"},
                          "five_hour": {"utilization": 2.0}})
        week, resets, window = self.run_usage(0, out)
        self.assertEqual((week, window), (31.4, 2.0))
        self.assertEqual(resets, RESET)

    def test_failure_is_an_error_not_a_guess(self):
        with self.assertRaises(RuntimeError):
            self.run_usage(2, "")
        with self.assertRaises(RuntimeError):
            self.run_usage(0, '{"seven_day": {}}')

    def test_waits_for_the_pipeline(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(bg, "LOG", Path(d) / "g.jsonl"), \
                mock.patch.object(bg, "pipeline_running", return_value=True), \
                mock.patch.object(bg, "read_usage") as usage, \
                mock.patch.object(bg, "run_step") as step:
            self.assertEqual(bg.main([]), 0)
            usage.assert_not_called()
            step.assert_not_called()

    def test_unreadable_usage_never_burns(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(bg, "LOG", Path(d) / "g.jsonl"), \
                mock.patch.object(bg, "pipeline_running", return_value=False), \
                mock.patch.object(bg, "read_usage", side_effect=RuntimeError("down")), \
                mock.patch.object(bg, "run_step") as step:
            self.assertEqual(bg.main([]), 0)
            step.assert_not_called()


class Shards(unittest.TestCase):
    def test_every_name_in_exactly_one_shard(self):
        names = ["doc-%d.txt" % i for i in range(200)]
        a = {n for n in names if es.in_shard(n, (0, 2))}
        b = {n for n in names if es.in_shard(n, (1, 2))}
        self.assertEqual(a | b, set(names))
        self.assertFalse(a & b)
        self.assertGreater(len(a), 60)

    def test_parse_shard(self):
        self.assertEqual(es.parse_shard("1/2"), (1, 2))
        for bad in ("2/2", "x", "1/0"):
            with self.assertRaises(Exception):
                es.parse_shard(bad)

    def test_failure_state_merges_instead_of_overwriting(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(es, "STRUCTURED_DIR", Path(d)):
            es.save_failure_state({"a.txt": {"fail_count": 1}, "b.txt": {"fail_count": 1}})
            one = es._Touched(es.load_failure_state())
            two = es._Touched(es.load_failure_state())
            es.record_failure(one, "a.txt", "timeout")
            es.clear_failure(two, "b.txt")
            es.record_failure(two, "c.txt", "timeout")
            es.save_failure_state(one, touched=one.touched)
            es.save_failure_state(two, touched=two.touched)
            final = es.load_failure_state()
            self.assertEqual(final["a.txt"]["fail_count"], 2)
            self.assertNotIn("b.txt", final)
            self.assertEqual(final["c.txt"]["fail_count"], 1)


if __name__ == "__main__":
    unittest.main()
