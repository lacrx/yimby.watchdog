#!/usr/bin/env python3
"""Scheduled recess must not trip the doctor's cadence rule; Laserfiche dates by meeting date."""

from __future__ import annotations

import sys
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

import pipeline_doctor  # noqa: E402
from scrapers import laserfiche  # noqa: E402


def _series(start, end, step=10):
    out, d = [], start
    while d <= end:
        out.append(d)
        d += timedelta(days=step)
    return out


def _vista_dates():
    ds = (_series(date(2025, 1, 7), date(2025, 12, 9))
          + _series(date(2026, 1, 13), date(2026, 11, 22))
          + [date(2026, 12, 2)])
    return {f"{d}.txt": d.isoformat() for d in ds}


class RecessCadence(unittest.TestCase):
    def setUp(self):
        self._orig = (pipeline_doctor.load_agencies,
                      pipeline_doctor._load_doc_dates,
                      pipeline_doctor._newest_meeting_row)
        pipeline_doctor.load_agencies = lambda: {"vista": {"name": "City of Vista"}}
        pipeline_doctor._load_doc_dates = lambda slug: _vista_dates()
        pipeline_doctor._newest_meeting_row = lambda slug: ""

    def tearDown(self):
        (pipeline_doctor.load_agencies,
         pipeline_doctor._load_doc_dates,
         pipeline_doctor._newest_meeting_row) = self._orig

    def test_december_recess_is_not_flagged(self):
        self.assertEqual(pipeline_doctor.find_stale_agencies(today=date(2026, 12, 29)), [])

    def test_silence_past_last_years_gap_is_flagged(self):
        names = [n for n, _, _ in pipeline_doctor.find_stale_agencies(today=date(2027, 1, 25))]
        self.assertEqual(names, ["City of Vista"])

    def _cadence(self, dates, today):
        """Run with a 90-day doc_stale_days, so only the cadence rule can flag."""
        pipeline_doctor.load_agencies = lambda: {"vista": {"name": "City of Vista",
                                                            "doc_stale_days": 90}}
        pipeline_doctor._load_doc_dates = lambda slug: {f"{d}.txt": d.isoformat() for d in dates}
        return [r for _, _, r in pipeline_doctor.find_stale_agencies(today=today)]

    def test_silence_longer_than_last_years_gap_hits_the_cadence_rule(self):
        # Last year's gap Dec 9 - Jan 13 is 35 days; 50 days of silence is past it + 7.
        got = self._cadence(_series(date(2025, 1, 7), date(2025, 12, 9))
                            + _series(date(2026, 1, 13), date(2026, 12, 2)), date(2027, 1, 21))
        self.assertEqual(len(got), 1)
        self.assertIn("normally meets every", got[0])

    def test_last_years_outage_elsewhere_does_not_excuse_this_silence(self):
        # Last year's long gap (an outage) began in October, not near Dec 2.
        got = self._cadence(_series(date(2025, 1, 7), date(2025, 10, 1))
                            + _series(date(2026, 1, 13), date(2026, 12, 2)), date(2026, 12, 29))
        self.assertEqual(len(got), 1)
        self.assertIn("normally meets every", got[0])

    def test_a_gap_too_long_to_be_a_recess_does_not_excuse(self):
        # Last year went quiet on Dec 2 too, but for 60 days: an outage, not a break.
        got = self._cadence(_series(date(2025, 1, 2), date(2025, 12, 2))
                            + _series(date(2026, 1, 31), date(2026, 12, 2)), date(2026, 12, 29))
        self.assertEqual(len(got), 1)


class LaserficheDate(unittest.TestCase):
    def test_meeting_date_beats_posting_date(self):
        md = {"fInfo": [{"name": "Date Posted", "values": ["12/02/2026"]},
                        {"name": "Meeting Date", "values": ["12/08/2026"]}]}
        self.assertEqual(laserfiche.extract_date("x", md), datetime(2026, 12, 8))


if __name__ == "__main__":
    unittest.main()
