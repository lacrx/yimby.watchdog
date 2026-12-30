"""eScribe type discovery returns special meetings of the configured body."""

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    import requests  # noqa: F401
    from scrapers import sandag
except ImportError:
    sandag = None

HTML = """<select>
<option>City Council Regular Meeting</option>
<option>City Council Special Meeting</option>
<option>Planning Commission Special Meeting</option>
<option>Cancellation Notice - City Council Regular Meeting</option>
</select>"""


@unittest.skipIf(sandag is None, "requests/bs4 not installed")
class TestSpecialTypes(unittest.TestCase):
    def test_special_council_type_discovered(self):
        session = mock.Mock()
        session.get.return_value = mock.Mock(text=HTML, raise_for_status=lambda: None)
        base = "https://pub-special-test.escribemeetings.com"
        got = sandag.special_types(session, base, "City Council Regular Meeting")
        self.assertEqual(got, ["City Council Special Meeting"])


    def _session(self):
        session = mock.Mock()
        session.get.return_value = mock.Mock(
            text="""<select>
<option>Regular City Council Meeting</option>
<option>City Council Special Meeting</option>
<option>Planning Commission - Regular Meeting</option>
<option>Planning Commission Special Meeting</option>
</select>""", raise_for_status=lambda: None)
        return session

    def test_stem_for_regular_city_council_meeting(self):
        got = sandag.special_types(self._session(), "https://pub-nc-test.escribemeetings.com",
                                   "Regular City Council Meeting")
        self.assertEqual(got, ["City Council Special Meeting"])

    def test_stem_with_trailing_dash(self):
        got = sandag.special_types(self._session(), "https://pub-dash-test.escribemeetings.com",
                                   "Planning Commission - Regular Meeting")
        self.assertEqual(got, ["Planning Commission Special Meeting"])

    def test_types_with_extra_qualifier_words_still_match(self):
        session = mock.Mock()
        session.get.return_value = mock.Mock(
            text="""<select>
<option>Special Meeting of the City Council</option>
<option>City Council Special Meeting - Closed Session</option>
<option>Planning Commission Special Meeting</option>
<option>Special Joint City Council Housing Authority Meeting</option>
</select>""", raise_for_status=lambda: None)
        for i, body in enumerate(("City Council Regular Meeting", "Regular City Council Meeting")):
            got = sandag.special_types(session, f"https://pub-qual-{i}.escribemeetings.com", body)
            self.assertEqual(got, ["Special Meeting of the City Council",
                                   "City Council Special Meeting - Closed Session",
                                   "Special Joint City Council Housing Authority Meeting"])

    def test_warning_mentions_special_meetings(self):
        session = mock.Mock()
        session.get.side_effect = RuntimeError("boom")
        with mock.patch("builtins.print") as p:
            sandag.special_types(session, "https://pub-warn-test.escribemeetings.com",
                                 "City Council Regular Meeting")
        self.assertIn("special meetings", " ".join(str(c.args[0]) for c in p.call_args_list))


if __name__ == "__main__":
    unittest.main()
