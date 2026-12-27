"""Laserfiche 429s: wait what the portal asks, walk only the recheck window, fail per body.

Vista's first listing POST got 429 every night after Poway's full multi-year walk, and the
uncaught HTTPError killed the whole agency.
"""
import sys
import tempfile
import unittest
from argparse import Namespace
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scrapers"))
import laserfiche as lf


def resp(status, headers=None, data=None):
    r = mock.Mock(status_code=status, headers=headers or {})
    r.json.return_value = {"data": data}
    if status >= 400:
        r.raise_for_status.side_effect = requests.HTTPError(f"{status}", response=r)
    return r


class RateLimitTest(unittest.TestCase):
    def test_429_waits_retry_after_then_retries(self):
        client = lf.LaserficheClient.__new__(lf.LaserficheClient)
        client.repo = "r-test"
        client.api_headers = {}
        client.session = mock.Mock()
        client.session.post.side_effect = [resp(429, {"Retry-After": "5"}), resp(200, data=[1, 2])]
        with mock.patch.object(lf.time, "sleep") as sleep:
            ids = client.get_folder_ids(49714)
        self.assertEqual(ids, [1, 2])
        sleep.assert_any_call(5)
        self.assertEqual(client.session.post.call_count, 2)


    def _client(self, responses):
        client = lf.LaserficheClient.__new__(lf.LaserficheClient)
        client.repo = "r-test"
        client.api_headers = {}
        client.session = mock.Mock()
        client.session.post.side_effect = responses
        return client

    def test_bad_retry_after_falls_back_to_backoff(self):
        for bad in ("-5", "nan", "inf"):
            client = self._client([resp(429, {"Retry-After": bad}), resp(200, data=[1])])
            with mock.patch.object(lf.time, "sleep") as sleep:
                self.assertEqual(client.get_folder_ids(1), [1])
            sleep.assert_called_once_with(60)

    def test_after_exhausted_429_later_requests_fail_fast(self):
        client = self._client([resp(429)] * 4 + [resp(429)])
        with mock.patch.object(lf.time, "sleep") as sleep:
            with self.assertRaises(requests.HTTPError):
                client.get_folder_ids(1)
            self.assertEqual(sleep.call_count, 3)
            with self.assertRaises(requests.HTTPError):
                client.get_folder_ids(2)
            self.assertEqual(sleep.call_count, 3)
        self.assertEqual(client.session.post.call_count, 5)


class FetchTest(unittest.TestCase):
    def test_recent_full_walk_narrows_and_one_body_failing_does_not_stop_the_rest(self):
        yesterday = (datetime.now() - timedelta(days=1)).isoformat()
        state = {"last_fetch": yesterday, "last_full_walk": yesterday, "meetings": {}}
        cfg = {"name": "Vista", "laserfiche_repo": "r-x", "body_folders": {"A": 1, "B": 2}}
        tmp = Path(tempfile.mkdtemp())
        err = requests.HTTPError("429", response=mock.Mock(status_code=429, headers={}))
        with mock.patch.object(lf, "load_agencies", return_value={"vista": cfg}), \
                mock.patch.object(lf, "agency_data_dir", return_value=tmp), \
                mock.patch.object(lf, "load_json", return_value=state), \
                mock.patch.object(lf, "save_json"), \
                mock.patch.object(lf, "rebuild_doc_index"), \
                mock.patch.object(lf, "log_discovery"), \
                mock.patch.object(lf, "LaserficheClient"), \
                mock.patch.object(lf, "collect_docs", side_effect=[err, []]) as collect, \
                mock.patch.object(lf.civic_utils, "log_failure") as logged:
            with self.assertRaises(SystemExit) as cm:
                lf.cmd_fetch(Namespace(agency="vista", years="7", deep=False))
        self.assertEqual(cm.exception.code, 1)
        self.assertEqual(collect.call_count, 2)
        floor = (datetime.now() - timedelta(days=90)).year
        for call in collect.call_args_list:
            self.assertGreaterEqual(call.args[2], floor)
        logged.assert_called_once()
        self.assertEqual(logged.call_args.kwargs["platform"], "laserfiche")


if __name__ == "__main__":
    unittest.main()
