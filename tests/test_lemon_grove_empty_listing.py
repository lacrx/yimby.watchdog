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

    def test_stored_meeting_without_url_is_found_on_the_archive(self):
        dt = datetime.now() - timedelta(days=2)
        for name, extra in [("lg-regular-city-council-meeting-x", {}),
                            ("lg-old-duplicate-x", {"superseded_by": "lg-regular-city-council-meeting-x"})]:
            mdir = self.data / "meetings" / name
            mdir.mkdir(parents=True)
            (mdir / "meeting.json").write_text(json.dumps(dict(
                id=name, body="Regular City Council Meeting", date=dt.strftime("%m/%d/%Y"), **extra)))
        detail = f"/council/Detail/{dt:%Y-%m-%d}-1800-Regular-City-Council-Meeting"
        uuid = "f125d50e-fa80-404d-91f5-b51f0103aa47"
        pages = {lemon_grove.ARCHIVE_URL: f"<a href='https://events.lemongrove.ca.gov{detail}'>Council</a>",
                 lemon_grove.BASE_URL + detail: f"<a href='{detail}/{uuid}'>Agenda</a>"}
        got = []

        class S(_Session):
            def get(self, url, **kw):
                got.append(url)
                return _Resp(text=pages.get(url, EMPTY_PAGE))

        saved = []
        with mock.patch.object(lemon_grove.http, "session", lambda *a, **k: S(None)), \
                mock.patch.object(lemon_grove, "meeting_needs_recheck", lambda *a, **k: True), \
                mock.patch.object(lemon_grove, "download_pdf", lambda u, d, **k: saved.append(d.name)):
            lemon_grove.cmd_fetch(Namespace(years="1"))
        self.assertEqual(got.count(lemon_grove.ARCHIVE_URL), 1)
        self.assertIn(lemon_grove.BASE_URL + detail, got)
        self.assertEqual(saved, ["lg-regular-city-council-meeting-x-Agenda.pdf"])

    def test_detail_documents_found_on_lowercase_paths(self):
        uuid = "f125d50e-fa80-404d-91f5-b51f0103aa47"
        html = (f"<a href='/default/detail/2027-01-12-1800-Regular-Council/{uuid}'>Agenda</a>"
                f"<a href='/council/Detail/2027-01-12-1800-Regular-Council/{uuid}'>Packet</a>")
        self.assertEqual(len(lemon_grove._parse_detail(html, "")), 2)

    def test_detail_re_is_case_insensitive(self):
        html = "<a href='/Default/detail/2027-01-12-1800-Regular-Council'>Council</a>"
        self.assertEqual(len(lemon_grove._parse_listing(html)), 1)



@unittest.skipIf(lemon_grove is None, "requests/bs4 not installed")
class TestArchiveMatch(unittest.TestCase):
    URLS = ["https://events.lemongrove.ca.gov/council/Detail/2026-07-28-1800-Special-Joint-Meeting-City-Council-amp-School-Boar"]

    def test_single_url_for_the_date_wins(self):
        self.assertEqual(lemon_grove._archive_match(self.URLS, "Sp Jt Meeting: LG School"), self.URLS[0])

    def test_two_urls_pick_by_body_words(self):
        urls = self.URLS + ["https://events.lemongrove.ca.gov/council/Detail/2026-07-28-1700-Regular-Planning-Commission-Meeting"]
        self.assertEqual(lemon_grove._archive_match(urls, "Regular Planning Commission Meeting"), urls[1])
        self.assertIsNone(lemon_grove._archive_match(urls, "Budget Workshop"))


if __name__ == "__main__":
    unittest.main()
