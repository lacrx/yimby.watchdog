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
    def test_morning_and_evening_never_burn(self):
        for h in (7, 9, 17, 19, 23, 0):
            go, why, _ = bg.decide(at(22, h), 5, RESET, 0)
            self.assertFalse(go, h)
            self.assertEqual(why, "outside the burn hours")

    def test_day_slot_has_a_lower_window_cap(self):
        go, why, _ = bg.decide(at(22, 14), 30, RESET, 50)
        self.assertEqual((go, why), (True, "day"))
        go, why, _ = bg.decide(at(22, 14), 30, RESET, 61)
        self.assertFalse(go)
        self.assertEqual(why, "no window room")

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
            return bg.read_claude_usage()

    def test_reads_the_fields_it_needs(self):
        out = json.dumps({"seven_day": {"utilization": 31, "utilization_precise": 31.4,
                                        "resets_at": "2026-12-25T19:00:00+00:00"},
                          "five_hour": {"utilization": 2.0}})
        week, resets, window, win_resets = self.run_usage(0, out)
        self.assertEqual((week, window), (31.4, 2.0))
        self.assertEqual(resets, RESET)
        self.assertIsNone(win_resets)

    def test_failure_is_an_error_not_a_guess(self):
        with self.assertRaises(RuntimeError):
            self.run_usage(2, "")
        with self.assertRaises(RuntimeError):
            self.run_usage(0, '{"seven_day": {}}')

    def test_expired_login_falls_back_to_the_stream_event(self):
        event = {"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": {
            "five_hour": {"utilization": 0.4, "resetsAt": 1798833000},
            "seven_day": {"utilization": 0.78, "resetsAt": 1798830000}}}}
        stream = '{"type": "system"}\n' + json.dumps(event) + "\n"
        runs = [mock.Mock(returncode=2, stdout="", stderr="login expired"),
                mock.Mock(returncode=0, stdout=stream, stderr="")]
        with mock.patch.object(bg.subprocess, "run", side_effect=runs) as run:
            week, resets, window, win_resets = bg.read_usage()
        self.assertIn("stream-json", run.call_args_list[1].args[0])
        self.assertEqual((week, window), (78.0, 40.0))
        self.assertEqual(resets, datetime(2027, 1, 1, 11, 0, tzinfo=PT))
        self.assertEqual(win_resets, datetime(2027, 1, 1, 11, 50, tzinfo=PT))

    def test_no_event_in_the_fallback_is_still_an_error(self):
        runs = [mock.Mock(returncode=2, stdout="", stderr="login expired"),
                mock.Mock(returncode=1, stdout='{"type": "result"}\n', stderr="")]
        with mock.patch.object(bg.subprocess, "run", side_effect=runs), \
                self.assertRaises(RuntimeError):
            bg.read_usage()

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


class Steering(unittest.TestCase):
    R = bg.DEFAULT_RATE  # 2.5 window points per worker per 15-minute step

    def test_raises_slowly_toward_the_room(self):
        # 60 points, 30 minutes to the reset: 12 workers would spend it; raise by 2.
        self.assertEqual(bg.plan_workers(2, self.R, 60, 30, 15), 4)
        self.assertEqual(bg.plan_workers(4, self.R, 60, 30, 15), 6)
        self.assertEqual(bg.plan_workers(7, self.R, 60, 30, 15), bg.MAX_WORKERS)
        # 60 points over 60 minutes is 6 workers: it settles there.
        self.assertEqual(bg.plan_workers(6, self.R, 60, 60, 15), 6)

    def test_eases_off_when_time_is_long(self):
        # 30 points over 4 hours is about 1 worker; it steps down by 2, not to 1.
        self.assertEqual(bg.plan_workers(6, self.R, 30, 240, 15), 4)

    def test_drops_at_once_near_the_cap(self):
        # 10 points: (10 - 3) / 2.5 = 2 workers keep one step inside it.
        self.assertEqual(bg.plan_workers(8, self.R, 10, 60, 15), 2)

    def test_no_room_means_no_step(self):
        self.assertEqual(bg.plan_workers(4, self.R, bg.SAFETY, 60, 15), 0)
        self.assertEqual(bg.plan_workers(4, self.R, 4.5, 60, 15), 0)


class Idle(unittest.TestCase):
    NOW = at(22, 14)
    WIN = at(22, 16)

    def prev(self, minutes_ago, window, go=False, resets=None):
        return {"ts": (self.NOW - timedelta(minutes=minutes_ago)).isoformat(), "go": go,
                "window": window, "window_resets": (resets or self.WIN).isoformat()}

    def test_flat_window_is_idle(self):
        self.assertTrue(bg.idle(self.prev(15, 10.0), self.NOW, 10.3, self.WIN))

    def test_rising_window_is_not(self):
        self.assertFalse(bg.idle(self.prev(15, 10.0), self.NOW, 11.0, self.WIN))

    def test_stale_burning_or_rolled_readings_prove_nothing(self):
        self.assertFalse(bg.idle(self.prev(40, 10.0), self.NOW, 10.0, self.WIN))
        self.assertFalse(bg.idle(self.prev(15, 10.0, go=True), self.NOW, 10.0, self.WIN))
        self.assertFalse(bg.idle(self.prev(15, 10.0, resets=at(22, 13)), self.NOW, 1.0, self.WIN))
        self.assertFalse(bg.idle(None, self.NOW, 0.0, self.WIN))

    def run_main(self, prev, usage):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "g.jsonl"
            log.write_text(json.dumps(prev) + "\n")
            with mock.patch.object(bg, "LOG", log), \
                    mock.patch.object(bg, "datetime", wraps=datetime) as dt, \
                    mock.patch.object(bg, "pipeline_running", return_value=False), \
                    mock.patch.object(bg, "read_usage", side_effect=usage), \
                    mock.patch.object(bg, "run_step", return_value=0) as step:
                dt.now.return_value = self.NOW
                bg.main([])
                return step, [json.loads(l) for l in log.read_text().splitlines()[1:]]

    def test_day_waits_for_proof_of_idle(self):
        step, rows = self.run_main(self.prev(15, 5.0), [(30, RESET, 9.0, self.WIN)])
        step.assert_not_called()
        self.assertEqual(rows[-1]["reason"], "day: not idle yet")

    def test_day_stops_when_someone_else_uses_the_plan(self):
        # Idle, so it burns; 2 workers x 13 min should cost ~4.3 points, it cost 20.
        step, rows = self.run_main(self.prev(15, 9.0), [(30, RESET, 9.0, self.WIN),
                                                        (31, RESET, 29.0, self.WIN)])
        self.assertEqual(step.call_count, 1)
        self.assertEqual(rows[-1]["reason"], "day: plan in use by someone else")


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
