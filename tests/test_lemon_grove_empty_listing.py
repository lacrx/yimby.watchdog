#!/usr/bin/env python3
"""Lemon Grove's listing shows upcoming meetings only; an empty one is not always a failure.

    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from argparse import Namespace
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

try:
    import requests
    from scrapers import lemon_grove
except ImportError:
    lemon_grove = None

# The shape the live portal served on 2026-12-20 with nothing scheduled.
EMPTY_PAGE = ("<html><body><div id=\"govstackEvents\"><a href='/council/Index'>Council</a>"
              "<table><tr><td>No Events Available between Sunday, December 20, 2026 - "
              "Monday, December 20, 2027</td></tr></table></div></body></html>")
# A redesign the parser cannot read: it loads, but is not the empty portal.
CHANGED_PAGE = "<html><body><div id='new-calendar'><a href='/events/2027-01-12'>Council</a></div></body></html>"


class _Resp:
    def __init__(self, status=200, text=EMPTY_PAGE):
        self.status_code = status
        self.text = text

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error", response=self)


class _Session:
    def __init__(self, resp):
        self.resp = resp
        self.headers = {}

    def get(self, url, **kw):
        return self.resp


@unittest.skipIf(lemon_grove is None, "requests/bs4 not installed")
class TestEmptyListing(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / "lemon_grove"
        for name, val in [
            ("agency_data_dir", lambda slug: self.data),
            ("rebuild_doc_index", lambda *a, **k: None),
            ("log_discovery", lambda *a, **k: None),
        ]:
            p = mock.patch.object(lemon_grove, name, val)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(lemon_grove.time, "sleep", lambda s: None)
        p.start()
        self.addCleanup(p.stop)

    def _seed(self, days_ago):
        dt = datetime.now() - timedelta(days=days_ago)
        mdir = self.data / "meetings" / "lg-regular-city-council-meeting-seed"
        mdir.mkdir(parents=True)
        (mdir / "meeting.json").write_text(json.dumps({
            "id": mdir.name,
            "body": "Regular City Council Meeting",
            "date": dt.strftime("%m/%d/%Y"),
            "detail_url": "https://events.lemongrove.ca.gov/council/Detail/x-1800-y",
        }))

    def _run(self, resp):
        with mock.patch.object(lemon_grove.http, "session", lambda *a, **k: _Session(resp)):
            lemon_grove.cmd_fetch(Namespace(years="1"))

    def test_empty_listing_after_recent_meeting_is_not_failure(self):
        self._seed(2)
        self._run(_Resp())  # must not raise SystemExit

    def test_empty_listing_after_long_silence_fails(self):
        self._seed(60)
        with self.assertRaises(SystemExit) as cm:
            self._run(_Resp())
        self.assertEqual(cm.exception.code, 3)

    def test_listing_http_error_still_fails(self):
        self._seed(2)
        with self.assertRaises(SystemExit) as cm:
            self._run(_Resp(status=403))
        self.assertEqual(cm.exception.code, 3)

    def test_changed_page_with_no_parsed_meetings_fails(self):
        self._seed(2)
        with self.assertRaises(SystemExit) as cm:
            self._run(_Resp(text=CHANGED_PAGE))
        self.assertEqual(cm.exception.code, 3)

    def test_detail_documents_found_on_lowercase_paths(self):
        uuid = "f125d50e-fa80-404d-91f5-b51f0103aa47"
        html = (f"<a href='/default/detail/2027-01-12-1800-Regular-Council/{uuid}'>Agenda</a>"
                f"<a href='/council/Detail/2027-01-12-1800-Regular-Council/{uuid}'>Packet</a>")
        self.assertEqual(len(lemon_grove._parse_detail(html, "")), 2)

    def test_detail_re_is_case_insensitive(self):
        html = "<a href='/Default/detail/2027-01-12-1800-Regular-Council'>Council</a>"
        self.assertEqual(len(lemon_grove._parse_listing(html)), 1)


if __name__ == "__main__":
    unittest.main()
