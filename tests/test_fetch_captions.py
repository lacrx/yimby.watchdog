#!/usr/bin/env python3
"""Free captions: parsing the three hosts' formats, choosing a source, and when to recheck.

    python3 -m unittest discover -s tests -v
"""
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    from transforms import fetch_captions as fc
except ImportError:  # CI installs requests; a bare checkout may not have it
    fc = None

GRANICUS = {"platform": "granicus", "base_url": "https://sandiego.granicus.com"}
SWAGIT = {"platform": "swagit", "base_url": "https://carlsbadca.new.swagit.com"}


@unittest.skipIf(fc is None, "requests not installed")
class ParseVtt(unittest.TestCase):
    def test_granicus_cues_tags_and_repeats(self):
        vtt = ("WEBVTT\n\n00:54:45.250 --> 00:54:47.418\nWE'RE NOT OPPOSED TO\n\n"
               "00:54:47.418 --> 00:54:49.454\n<c>THE DEVELOPERS</c> &amp; BUILD,\n\n"
               "00:54:49.454 --> 00:54:51.000\nTHE DEVELOPERS & BUILD,\n\n"
               "00:54:51.000 --> 00:54:52.000\n\n")
        self.assertEqual(fc.parse_vtt(vtt), [
            {"start": 3285.25, "end": 3287.418, "text": "WE'RE NOT OPPOSED TO"},
            {"start": 3287.418, "end": 3289.454, "text": "THE DEVELOPERS & BUILD,"},
        ])

    def test_swagit_numbered_cues_and_short_stamps(self):
        vtt = "WEBVTT\n\n1\n00:00:02.490 --> 00:00:04.110\nCalling to order.\n\n2\n01:05.000 --> 01:06.500 align:start\nRoll.\n"
        self.assertEqual(fc.parse_vtt(vtt), [
            {"start": 2.49, "end": 4.11, "text": "Calling to order."},
            {"start": 65.0, "end": 66.5, "text": "Roll."},
        ])

    def test_empty_granicus_file(self):
        self.assertEqual(fc.parse_vtt("WEBVTT\n"), [])


@unittest.skipIf(fc is None, "requests not installed")
class ParseYoutube(unittest.TestCase):
    def test_json3_skips_appends_and_blank(self):
        data = {"events": [
            {"tStartMs": 0, "dDurationMs": 999999},
            {"tStartMs": 199200, "dDurationMs": 4000, "segs": [{"utf8": "Hello"}, {"utf8": " everybody."}]},
            {"tStartMs": 201270, "dDurationMs": 1930, "aAppend": 1, "segs": [{"utf8": "\n"}]},
            {"tStartMs": 203000, "dDurationMs": 1000, "segs": [{"utf8": " "}]},
        ]}
        self.assertEqual(fc.parse_json3(data), [{"start": 199.2, "end": 203.2, "text": "Hello everybody."}])

    def test_track_choice(self):
        def t(url):
            return [{"ext": "vtt", "url": url + ".vtt"}, {"ext": "json3", "url": url}]
        self.assertEqual(fc.pick_youtube_track({"subtitles": {"en-US": t("human")},
                                                "automatic_captions": {"en-orig": t("auto")}}), "human")
        self.assertEqual(fc.pick_youtube_track({"automatic_captions": {"en": t("tr"), "en-orig": t("orig")}}), "orig")
        self.assertIsNone(fc.pick_youtube_track({"automatic_captions": {"es": t("es")}}))


@unittest.skipIf(fc is None, "requests not installed")
class CaptionSource(unittest.TestCase):
    def test_granicus_clip_rows_only(self):
        self.assertEqual(fc.caption_source({"id": "clip-9542"}, GRANICUS, {}),
                         ("granicus", "https://sandiego.granicus.com/videos/9542/captions.vtt"))
        self.assertIsNone(fc.caption_source({"id": "evt-8994"}, GRANICUS, {}))
        self.assertIsNone(fc.caption_source({"id": "evt-8994", "superseded_by": "clip-9543"}, GRANICUS, {}))
        # A video-only clip is marked no_assets; its captions are still wanted.
        self.assertIsNotNone(fc.caption_source({"id": "clip-5", "no_assets": True}, GRANICUS, {}))

    def test_swagit_and_youtube_urls(self):
        self.assertEqual(fc.caption_source({"id": "cb-x", "video_url": "https://carlsbadca.new.swagit.com/videos/395041"}, SWAGIT, {}),
                         ("swagit", "https://carlsbadca.new.swagit.com/videos/395041"))
        yt = "https://youtube.com/live/iM1rKgtVdBI?feature=share"
        self.assertEqual(fc.caption_source({"id": "a1", "video_url": yt}, {"platform": "custom_html"}, {}), ("youtube", yt))
        # Oceanside's playlist matches live only in the batch file.
        self.assertEqual(fc.caption_source({"id": "1219583"}, {"platform": "legistar_html"},
                                           {"1219583": "https://www.youtube.com/watch?v=TBW_zBP0uWo"})[0], "youtube")
        self.assertIsNone(fc.caption_source({"id": "n", "video_url": "https://youtube.com/GoNCTD"}, {}, {}))
        self.assertIsNone(fc.caption_source({"id": "c", "video_url": "https://x.swagit.com/videos/1", "cancelled": True}, SWAGIT, {}))


@unittest.skipIf(fc is None, "requests not installed")
class Clean(unittest.TestCase):
    def seg(self, text):
        return {"start": 0, "end": 1, "text": text}

    def test_noise_cues_dropped_speech_kept(self):
        speech = [self.seg("Calling the meeting to order. Please take roll, council member.")] * 8
        noise = [self.seg("&o&o&o&o&o&o&o&o&o&o"), self.seg("x\x7fx\x7f"), self.seg("nenenenenenenenenene")]
        self.assertEqual(fc.clean(noise + speech), speech)

    def test_noise_only_file_is_no_captions(self):
        # San Marcos clip-44: letters with no words in them.
        self.assertEqual(fc.clean([self.seg("FFCCCCGFGCCC"), self.seg("cAcAcAcAcAcAcAcAcAcAcACACABABA")] * 30), [])
        self.assertEqual(fc.clean([self.seg("not going to be a")]), [])

    def test_numbers_are_not_noise(self):
        s = [self.seg("The budget adds 100000 dollars ... for the housing program next year.")] * 6
        self.assertEqual(fc.clean(s), s)


@unittest.skipIf(fc is None, "requests not installed")
class Due(unittest.TestCase):
    today = date(2026, 12, 19)

    def test_rules(self):
        recent, old = date(2026, 12, 10), date(2026, 10, 1)
        self.assertTrue(fc.due(None, old, self.today))
        self.assertTrue(fc.due({"status": "error", "checked": "2026-12-19"}, old, self.today))
        self.assertFalse(fc.due({"status": "error", "errors": fc.MAX_ERRORS}, old, self.today))
        self.assertFalse(fc.due({"status": "ok"}, recent, self.today))
        self.assertTrue(fc.due({"status": "none", "checked": "2026-12-18"}, recent, self.today))
        self.assertFalse(fc.due({"status": "none", "checked": "2026-12-19"}, recent, self.today))
        self.assertFalse(fc.due({"status": "none", "checked": "2026-11-01"}, old, self.today))
        self.assertFalse(fc.due({"status": "none", "checked": "2026-11-01"}, None, self.today))


class TranscriptQueue(unittest.TestCase):
    """extract_structured.queue_for: transcripts follow their meeting's date and agency."""

    @classmethod
    def setUpClass(cls):
        try:
            from transforms.extract_structured import queue_for
        except ImportError as e:
            raise unittest.SkipTest(f"extract_structured not importable: {e}")
        cls.q = staticmethod(queue_for)

    def test_rules(self):
        cut, today = "2026-12-05", "2026-12-19"

        def q(*a, **k):
            return self.q(*a, today=today, **k)
        self.assertTrue(q({}, "2026-12-10", "hot", cut))
        self.assertFalse(q({}, "2025-01-01", "hot", cut))
        self.assertTrue(q({}, "2025-01-01", "cold", cut))
        self.assertTrue(q(None, "", "hot", cut))          # unknown meeting: never lost
        self.assertFalse(q(None, "", "cold", cut))
        self.assertFalse(q({"tally_only": True}, "2026-12-10", "hot", cut))
        fwd = {"forward_only": True, "enabled_date": "2026-07-13"}
        self.assertTrue(q(fwd, "2026-12-10", "hot", cut))
        # Inside the forward window but not recent: cold, even when skipping backlog.
        self.assertFalse(q(fwd, "2026-08-01", "hot", cut))
        self.assertTrue(q(fwd, "2026-08-01", "cold", cut, skip_forward_backlog=True))
        self.assertFalse(q(fwd, "2026-01-01", "hot", cut))
        self.assertFalse(q(fwd, "2026-01-01", "cold", cut, skip_forward_backlog=True))
        self.assertTrue(q(fwd, "2026-01-01", "cold", cut))
        # A future date is a scraper error, not a recent meeting.
        self.assertFalse(q({}, "2027-10-22", "hot", cut))
        self.assertTrue(q({}, "2027-10-22", "cold", cut))
        self.assertTrue(q({}, "2020-01-01", None, cut))


class _Resp:
    def __init__(self, status, text=""):
        self.status_code, self.text = status, text

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"{self.status_code} error")


class _Session:
    def __init__(self, vtt):
        self.vtt = vtt

    def get(self, url):
        if url.endswith(".vtt"):
            return self.vtt
        return _Resp(200, '<track kind="captions" src="https://swagit-video.granicus.com/c/x-en.vtt">')


@unittest.skipIf(fc is None, "requests not installed")
class FetchSwagit(unittest.TestCase):
    URL = "https://carlsbadca.new.swagit.com/videos/233300"
    DENIED = '<?xml version="1.0" encoding="UTF-8"?>\n<Error><Code>AccessDenied</Code><Message>Access Denied</Message></Error>'

    def test_missing_vtt_on_s3_is_no_captions(self):
        with self.assertRaises(fc.NoCaptions):
            fc.fetch_swagit(self.URL, _Session(_Resp(403, self.DENIED)))

    def test_other_403_is_still_an_error(self):
        import requests
        with self.assertRaises(requests.HTTPError):
            fc.fetch_swagit(self.URL, _Session(_Resp(403, "<html>Forbidden by WAF</html>")))


if __name__ == "__main__":
    unittest.main()
