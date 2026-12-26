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


if __name__ == "__main__":
    unittest.main()
