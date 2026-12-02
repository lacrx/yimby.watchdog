"""The Oceanside calendar grid pages at 100 rows; fetch must follow the pager."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scrapers"))
import oceanside

TARGET2 = "ctl00$ContentPlaceHolder1$gridCalendar$ctl00$ctl02$ctl00$ctl04"


def _page(rows, pager):
    cells = "".join(
        f'<tr class="rgRow"><td>{body}</td><td>{date}</td><td></td><td>6:00 PM</td>'
        f'<td><a href="MeetingDetail.aspx?ID={mid}">d</a></td><td></td><td></td><td></td></tr>'
        for body, date, mid in rows)
    return (
        '<html><body><form>'
        '<input type="hidden" name="__VIEWSTATE" value="vs">'
        '<input type="checkbox" name="ctl00$chk" value="on">'
        f'<div id="{oceanside.CALENDAR_GRID}"><table>{cells}</table>'
        f'<div class="rgNumPart">{pager}</div></div></form></body></html>')


PAGER_ON_1 = ('<a href="javascript:__doPostBack(\'x$ctl02\',\'\')">1</a>'
              f'<a href="javascript:__doPostBack(\'{TARGET2}\',\'\')">2</a>')
PAGER_ON_2 = '<a href="javascript:__doPostBack(\'x$ctl02\',\'\')">1</a><a>2</a>'


class Resp:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


class PagingTest(unittest.TestCase):
    def test_follows_pager_and_posts_viewstate(self):
        p1 = _page([("City Council", "12/5/2023", "1")], PAGER_ON_1)
        p2 = _page([("Planning Commission", "1/9/2023", "2")], PAGER_ON_2)
        session = mock.Mock()
        session.get.return_value = Resp(p1)
        session.post.return_value = Resp(p2)
        with mock.patch.object(oceanside.time, "sleep"):
            pages = oceanside.fetch_calendar_page(2023, session=session)
        self.assertEqual(len(pages), 2)
        url, = session.post.call_args.args
        form = session.post.call_args.kwargs["data"]
        self.assertEqual(url, f"{oceanside.BASE_URL}/Calendar.aspx")
        self.assertEqual(form["__EVENTTARGET"], TARGET2)
        self.assertEqual(form["__VIEWSTATE"], "vs")
        self.assertNotIn("ctl00$chk", form)
        bodies = [m["body"] for h in pages for m in oceanside.parse_meetings(h)]
        self.assertEqual(bodies, ["City Council", "Planning Commission"])

    def test_single_page_makes_no_post(self):
        session = mock.Mock()
        session.get.return_value = Resp(_page([("City Council", "1/1/2025", "3")], ""))
        self.assertEqual(len(oceanside.fetch_calendar_page(2025, session=session)), 1)
        session.post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
