"""APR records link to eTRAKiT by the tracking ID the city put in Table A.

tracking_keys must split multi-number IDs and ignore zero padding. crossref
must prefer the named permit over everything else on the parcel, fall back to
the parcel only for new-unit permits near the submit date, and say why an
unmatched record has no permit.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "loaders"))

try:
    import hcd_apr
except ImportError:  # needs requests; CI installs it, a bare checkout may not
    hcd_apr = None

PERMITS = [
    {"permit_no": "BLDG23-1547", "type": "BLD SFD OR DUPLEX", "apn": "111", "applied": "3/1/2023"},
    {"permit_no": "BLDG23-0100", "type": "BLD ROOFING", "apn": "111", "applied": "1/5/2023"},
    {"permit_no": "BLDG21-0620", "type": "BLD ACCESSORY DWELLING", "apn": "222", "applied": "2/1/2021"},
    {"permit_no": "BLDG24-0050", "type": "BLD ACCESSORY DWELLING", "apn": "333", "applied": "6/1/2024"},
]
PROJECTS = [{"project_no": "D22-00018", "type": "DEVELOPMENT PLAN", "status": "APPROVED"}]


@unittest.skipIf(hcd_apr is None, "requests not installed")
class TrackingKeys(unittest.TestCase):
    def test_splits_and_unpads(self):
        self.assertEqual(hcd_apr.tracking_keys("T22-00007, DB22-00009, D22-00018"),
                         ["T22-7", "DB22-9", "D22-18"])
        self.assertEqual(hcd_apr.tracking_keys("BLDG23-01547"), ["BLDG23-1547"])
        self.assertEqual(hcd_apr.tracking_keys(""), [])


@unittest.skipIf(hcd_apr is None, "requests not installed")
class Crossref(unittest.TestCase):
    def run_crossref(self, records):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "etrakit-permits-2023.jsonl").write_text("\n".join(json.dumps(p) for p in PERMITS))
            (d / "etrakit-projects-2022.jsonl").write_text("\n".join(json.dumps(p) for p in PROJECTS))
            apr = d / "apr.json"
            apr.write_text(json.dumps(records))
            with mock.patch.object(hcd_apr, "PERMITS_DIR", d), mock.patch.object(hcd_apr, "APR_FILE", apr), \
                    mock.patch("builtins.print"):
                hcd_apr.crossref_etrakit()
            return {r["jurs_tracking_id"]: r for r in json.loads(apr.read_text())}

    def test_methods_and_statuses(self):
        out = self.run_crossref([
            # names its permit; the roofing permit on the same parcel stays off
            {"jurs_tracking_id": "BLDG23-1547", "apn": "111", "app_submit_dt": "2023-02-01"},
            # names a planning project: matched, but no building permit
            {"jurs_tracking_id": "T22-00007, D22-00018", "apn": "999", "app_submit_dt": "2022-01-01",
             "application_status": "Pending"},
            # 2019 number we never scraped; the 2021 ADU on its parcel is outside the window
            {"jurs_tracking_id": "BLDG19-3661", "apn": "222", "app_submit_dt": "2019-01-01"},
            # unscraped prefix, parcel fallback inside the window
            {"jurs_tracking_id": "ADP24-00002", "apn": "333", "app_submit_dt": "2024-03-01"},
            # pending with nothing to find
            {"jurs_tracking_id": "RC24-00001", "apn": "444", "app_submit_dt": "2024-03-01",
             "application_status": "Pending"},
        ])
        named = out["BLDG23-1547"]
        self.assertEqual(named["match_method"], "tracking_id")
        self.assertEqual([p["permit_no"] for p in named["etrakit_permits"]], ["BLDG23-1547"])

        plan = out["T22-00007, D22-00018"]
        self.assertEqual((plan["match_method"], plan["has_building_permit"]), ("tracking_id", False))
        self.assertEqual(plan["etrakit_projects"][0]["project_no"], "D22-00018")

        old = out["BLDG19-3661"]
        self.assertEqual((old["match_method"], old["match_status"]), (None, "outside_scrape"))

        self.assertEqual(out["ADP24-00002"]["match_method"], "apn")
        self.assertEqual(out["RC24-00001"]["match_status"], "no_permit_yet")


if __name__ == "__main__":
    unittest.main()
