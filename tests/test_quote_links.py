import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from transforms.quote_links import find_second, seek_url  # noqa: E402

SEGS = [{"start": 10.0, "text": "good evening everyone"},
        {"start": 14.5, "text": "the state legislation coming down basically"},
        {"start": 18.2, "text": "tying City's hands and taking land use control"}]


class SeekUrl(unittest.TestCase):
    def test_each_host(self):
        self.assertEqual(seek_url("https://youtube.com/live/iM1rKgtVdBI?feature=share", 65),
                         "https://www.youtube.com/watch?v=iM1rKgtVdBI&t=65s")
        self.assertEqual(seek_url("https://sandiego.granicus.com/videos/9538/captions.vtt", 7),
                         "https://sandiego.granicus.com/player/clip/9538?entrytime=7")
        self.assertEqual(seek_url("https://carlsbadca.new.swagit.com/videos/154168", 90),
                         "https://carlsbadca.new.swagit.com/videos/154168?ts=90")
        self.assertIsNone(seek_url("https://example.com/v.mp4", 5))


class FindSecond(unittest.TestCase):
    def test_quote_spanning_lines(self):
        q = '"the state legislation coming down basically tying City\'s hands" - Mayor Sanchez'
        self.assertEqual(find_second(q, SEGS), 14.5)

    def test_misheard_first_word_still_found(self):
        self.assertEqual(find_second('"a state legislation coming down basically tying citys hands"', SEGS), 14.5)

    def test_absent_or_short(self):
        self.assertIsNone(find_second('"we will build ten thousand homes this year"', SEGS))
        self.assertIsNone(find_second('"good evening"', SEGS))
