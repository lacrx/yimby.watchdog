"""Laserfiche politeness: a Cloudflare challenge stops the run, the walk stays small.

The portal's 429 is Cloudflare's "Just a moment..." challenge, not a quota with a
Retry-After. Retrying it, or walking every year folder every night, kept workhorse blocked
from 2026-12-22 to 12-29 and lost every Poway and Vista document in that time.
"""
import sys
import tempfile
import time
import unittest
from argparse import Namespace
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scrapers"))
import laserfiche as lf


def resp(status, headers=None, data=None, content=b""):
    r = mock.Mock(status_code=status, headers=headers or {}, content=content, url="https://x/")
    r.json.return_value = {"data": data}
    if status >= 400:
        r.raise_for_status.side_effect = requests.HTTPError(f"{status}", response=r)
    return r


def bare_client():
    client = lf.LaserficheClient.__new__(lf.LaserficheClient)
    client.repo = "r-test"
    client.api_headers = {}
    client.session = mock.Mock()
    client._last = 0.0
    client.requests = 0
    return client


def folder(name, eid):
    return {"name": name, "entryId": eid, "type": 0, "extension": None}


def doc(name, eid, ext="pdf"):
    return {"name": name, "entryId": eid, "type": -2, "extension": ext}


class ChallengeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        patcher = mock.patch.object(lf.civic_utils, "DATA_DIR", self.tmp)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_challenge_raises_once_and_marks_the_host_blocked(self):
        client = bare_client()
        client.session.request.return_value = resp(
            429, {"cf-mitigated": "challenge"}, content=b"<html><title>Just a moment...</title>")
        with self.assertRaises(lf.PortalBlocked) as cm:
            client.list_folder(1)
        self.assertEqual(client.session.request.call_count, 1)  # no retry into the block
        self.assertIn("Just a moment", str(cm.exception))
        self.assertGreater(lf.blocked_until(), time.time())

    def test_requests_are_spaced(self):
        client = bare_client()
        client.session.request.return_value = resp(200, data={"results": [], "totalEntries": 0})
        with mock.patch.object(lf.time, "sleep") as sleep:
            client.list_folder(1)
            client.list_folder(2)
        self.assertTrue(sleep.called)
        self.assertLessEqual(max(c.args[0] for c in sleep.call_args_list), lf.MIN_INTERVAL)

    def test_a_blocked_host_is_not_contacted(self):
        lf.mark_blocked()
        cfg = {"name": "Vista", "laserfiche_repo": "r-x", "body_folders": {"A": 1}}
        with mock.patch.object(lf, "load_agencies", return_value={"vista": cfg}), \
                mock.patch.object(lf, "agency_data_dir", return_value=self.tmp), \
                mock.patch.object(lf, "LaserficheClient") as client, \
                mock.patch.object(lf.civic_utils, "log_failure") as logged:
            with self.assertRaises(SystemExit) as cm:
                lf.cmd_fetch(Namespace(agency="vista", years="7", deep=False))
        self.assertEqual(cm.exception.code, 1)
        client.assert_not_called()
        self.assertEqual(logged.call_args.kwargs["status"], "cooldown")


class ListFolderTest(unittest.TestCase):
    def test_pages_until_total_entries(self):
        client = bare_client()
        pages = [resp(200, data={"results": [doc("a", 1), doc("b", 2)], "totalEntries": 3}),
                 resp(200, data={"results": [doc("c", 3)], "totalEntries": 3})]
        client.session.request.side_effect = pages
        with mock.patch.object(lf, "LISTING_PAGE", 2), mock.patch.object(lf.time, "sleep"):
            got = client.list_folder(9)
        self.assertEqual([c["entryId"] for c in got], [1, 2, 3])
        self.assertEqual(client.session.request.call_count, 2)

    def test_a_document_id_returns_none(self):
        client = bare_client()
        client.session.request.return_value = resp(
            200, data={"failed": True, "errMsg": "Mismatched entry type"})
        with mock.patch.object(lf.time, "sleep"):
            self.assertIsNone(client.list_folder(9))


class WalkTest(unittest.TestCase):
    def test_one_listing_per_folder_and_held_meetings_are_not_listed(self):
        tree = {
            1: [folder("2020-2029", 2), folder("2010-2019", 3)],
            2: [folder("2026", 4)],
            4: [folder("Agenda Packet 2026 12-15", 5), folder("Agenda Packet 2026 12-01", 6)],
            5: [doc("Item 1", 50), doc("Map", 51, ext="tif"), doc("Scanned notice", 52, ext=None)],
            6: [doc("Item 1", 60)],
        }
        client = mock.Mock()
        client.list_folder.side_effect = lambda fid: tree[fid]
        docs = lf.collect_docs(client, 1, 2026, 2027, skip=lambda name: name.endswith("12-01"))
        self.assertEqual(docs, [(50, "Agenda Packet 2026 12-15", "Item 1")])
        listed = [c.args[0] for c in client.list_folder.call_args_list]
        self.assertEqual(listed, [1, 2, 4, 5])  # not 3 (out of range), not 6 (held)


class FetchTest(unittest.TestCase):
    def run_fetch(self, state, collect=None, download=True, client_error=None, files=(), info=None):
        cfg = {"name": "Vista", "laserfiche_repo": "r-x", "body_folders": {"A": 1, "B": 2}}
        tmp = Path(tempfile.mkdtemp())
        (tmp / "documents").mkdir()
        for name in files:
            (tmp / "documents" / name).write_text("text")
        self.tmp = tmp
        client = mock.Mock(requests=3)
        self.client = client
        if info is not None:
            client.get_doc_info.side_effect = info
        if isinstance(download, Exception):
            client.download_pdf.side_effect = download
        else:
            client.download_pdf.return_value = download
        make_client = mock.Mock(return_value=client, side_effect=client_error)
        with mock.patch.object(lf.civic_utils, "DATA_DIR", tmp), \
                mock.patch.object(lf, "load_agencies", return_value={"vista": cfg}), \
                mock.patch.object(lf, "agency_data_dir", return_value=tmp), \
                mock.patch.object(lf, "load_json", return_value=state), \
                mock.patch.object(lf, "save_json") as self.saved, \
                mock.patch.object(lf, "rebuild_doc_index"), \
                mock.patch.object(lf, "log_discovery"), \
                mock.patch.object(lf, "extract_text", return_value="text"), \
                mock.patch.object(lf, "LaserficheClient", make_client), \
                mock.patch.object(lf, "collect_docs", side_effect=collect) as coll, \
                mock.patch.object(lf.civic_utils, "log_failure") as logged:
            try:
                lf.cmd_fetch(Namespace(agency="vista", years="7", deep=False))
                code = 0
            except SystemExit as e:
                code = e.code
        return code, coll, logged

    def test_challenge_on_first_body_skips_the_rest(self):
        blocked = lf.PortalBlocked("429 challenge", response=mock.Mock(status_code=429))
        code, coll, logged = self.run_fetch({"last_fetch": None, "meetings": {}}, collect=[blocked])
        self.assertEqual(code, 1)
        self.assertEqual(coll.call_count, 1)  # body B is never walked
        logged.assert_called_once()

    def test_recent_full_walk_narrows_the_walk(self):
        yesterday = (datetime.now() - timedelta(days=1)).isoformat()
        state = {"last_fetch": yesterday, "last_full_walk": yesterday, "meetings": {}}
        code, coll, _ = self.run_fetch(state, collect=[[], []])
        self.assertEqual(code, 0)
        floor = (datetime.now() - timedelta(days=90)).year
        for call in coll.call_args_list:
            self.assertGreaterEqual(call.args[2], floor)

    def test_meeting_with_failed_downloads_is_not_recorded(self):
        state = {"last_fetch": None, "meetings": {}}
        old = "pc 2024 AG 02/20"
        code, _, _ = self.run_fetch(state, collect=[[(9, "", old)], []], download=False)
        self.assertEqual(code, 0)
        self.assertEqual(state["meetings"], {})  # retried next run, not lost past RECHECK_DAYS

    def test_download_budget_takes_newest_first_and_leaves_the_rest(self):
        state = {"last_fetch": None, "meetings": {}}
        docs = [(i, "", f"pc 2024 AG 03/{i:02d}") for i in range(1, 6)]
        with mock.patch.object(lf, "DOWNLOAD_BUDGET", 2):
            code, _, _ = self.run_fetch(state, collect=[docs, []])
        self.assertEqual(code, 0)
        self.assertEqual(sorted(state["meetings"]), ["vista-a-20240304", "vista-a-20240305"])
        self.assertNotIn("last_full_walk", state)  # backlog left: walk in full again

    def test_block_during_downloads_records_nothing_and_stops(self):
        state = {"last_fetch": None, "meetings": {}}
        blocked = lf.PortalBlocked("429 challenge", response=mock.Mock(status_code=429))
        code, coll, _ = self.run_fetch(state, collect=[[(9, "", "pc 2024 AG 02/20")], []],
                                       download=blocked)
        self.assertEqual(code, 1)
        self.assertEqual(state["meetings"], {})
        self.assertEqual(coll.call_count, 1)  # body B never walked

    def test_a_challenged_first_page_exits_nonzero(self):
        err = lf.PortalBlocked("429 challenge", response=mock.Mock(status_code=429))
        code, coll, logged = self.run_fetch({"last_fetch": None, "meetings": {}}, client_error=err)
        self.assertEqual(code, 1)
        coll.assert_not_called()
        logged.assert_called_once()

    def test_held_meeting_folders_are_skipped(self):
        state = {"last_fetch": None, "meetings": {"vista-a-20240220": {}, "vista-a-20240305": {}}}
        _, coll, _ = self.run_fetch(state, collect=[[], []], files=["vista-a-20240220-x.txt"])
        skip = coll.call_args_list[0].kwargs["skip"]
        self.assertTrue(skip("pc 2024 AG 02/20"))   # in state, with a file on disk
        self.assertFalse(skip("pc 2024 AG 03/05"))  # in state, nothing on disk: heals
        self.assertFalse(skip("pc 2024 AG 04/16"))  # not in state
        self.assertFalse(skip("pc 2020-2024 AG"))   # a year folder, no date

    def test_recorded_meeting_with_nothing_on_disk_is_fetched_again(self):
        # The 76 Vista meetings the old code recorded with every download failed.
        state = {"last_fetch": None, "meetings": {"vista-a-20240220": {}}}
        self.run_fetch(state, collect=[[(9, "", "pc 2024 AG 02/20")], []])
        self.assertIn("fetched", state["meetings"]["vista-a-20240220"])

    def test_a_document_failing_three_runs_is_marked_and_stops_blocking(self):
        state = {"last_fetch": None, "meetings": {}}
        docs = [(9, "", "pc 2024 AG 02/20")]
        for run in range(lf.DOC_GIVE_UP_RUNS):
            self.run_fetch(state, collect=[docs, []], download=False)
            if run < lf.DOC_GIVE_UP_RUNS - 1:
                self.assertEqual(state["meetings"], {})
        self.assertIn("vista-a-20240220", state["meetings"])
        self.assertEqual(state["doc_failures"], {})
        self.assertTrue(list((self.tmp / "documents").glob("*-9.pdf.nofile")))

    def test_bypass_giving_out_does_not_count_against_documents(self):
        state = {"last_fetch": None, "meetings": {}}
        with mock.patch.object(lf.civic_utils, "_cf_dead_domains", {"portal.laserfiche.com"}):
            self.run_fetch(state, collect=[[(9, "", "pc 2024 AG 02/20")], []], download=False)
        self.assertEqual(state["doc_failures"], {})
        self.assertEqual(state["meetings"], {})

    def test_busy_browser_does_not_count_against_documents(self):
        # Another process (escribe-sweep) holding the browser is no fault of the document.
        state = {"last_fetch": None, "meetings": {}}
        docs = [(9, "", "pc 2024 AG 02/20"), (10, "", "pc 2024 AG 02/20 b")]
        with mock.patch.object(lf.civic_utils, "_cf_busy_until", lf.time.time() + 300):
            self.run_fetch(state, collect=[docs, []], download=False)
        self.assertEqual(state["doc_failures"], {})
        self.assertEqual(state["meetings"], {})
        self.assertEqual(self.client.download_pdf.call_count, 1)  # stopped after the first

    def test_out_of_time_stops_downloads_and_still_saves(self):
        state = {"last_fetch": None, "meetings": {}}
        with mock.patch.object(lf, "RUN_SECONDS", -1):
            code, _, _ = self.run_fetch(state, collect=[[(9, "", "pc 2024 AG 02/20")], []])
        self.assertEqual(code, 0)
        self.client.download_pdf.assert_not_called()
        self.assertNotIn("last_full_walk", state)  # the backlog is not done
        self.saved.assert_called()

    def test_doc_info_error_records_no_partial_meeting(self):
        # Undated names need doc-info; a plain 500 on the second must not leave the meeting
        # recorded with only the first document.
        state = {"last_fetch": None, "meetings": {}}
        info = [{"metadata": {"fInfo": [{"name": "Meeting Date", "values": ["02/20/2024"]}]}},
                lf.requests.HTTPError("500", response=mock.Mock(status_code=500))]
        code, _, _ = self.run_fetch(state, collect=[[(9, "", "x"), (10, "", "y")], []], info=info)
        self.assertEqual(code, 1)
        self.assertEqual(state["meetings"], {})
        self.client.download_pdf.assert_not_called()

    def test_meeting_with_its_documents_is_recorded(self):
        state = {"last_fetch": None, "meetings": {}}
        code, _, _ = self.run_fetch(state, collect=[[(9, "", "pc 2024 AG 02/20")], []])
        self.assertEqual(code, 0)
        self.assertEqual(list(state["meetings"]), ["vista-a-20240220"])


if __name__ == "__main__":
    unittest.main()
