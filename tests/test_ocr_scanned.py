"""OCR picks scans across agencies and gives up on a scan once.

Seen 2026-12: 944 docs sat behind too_short markers; the OCR script knew only
Oceanside and the pipeline never ran it.

    python3 -m unittest discover -s tests -v
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
sys.path.insert(0, str(REPO_ROOT))

import ocr_scanned as o


class FindAndMark(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.docs = {s: root / s / "documents" for s in ("a", "b")}
        for d in self.docs.values():
            d.mkdir(parents=True)
        self.structured = root / "structured"
        self.structured.mkdir()

        def add(slug, stem, reason, pdf=True):
            d = self.docs[slug]
            (d / f"{stem}.txt").write_text("")
            (d / f"{stem}.txt.skip").write_text(json.dumps({"reason": reason}))
            if pdf:
                (d / f"{stem}.pdf").write_bytes(b"%PDF-1.4")

        add("a", "scan", "too_short")
        add("a", "nopdf", "too_short", pdf=False)
        add("a", "gaveup", "ocr_failed")
        add("b", "other", "garbled_pdf")
        add("b", "done", "too_short")
        (self.structured / "done.json").write_text("{}")

        self.patches = [
            mock.patch.object(o, "agency_docs_dir", lambda s: self.docs[s]),
            mock.patch.object(o, "STRUCTURED_DIR", self.structured),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_every_agency_scan_with_a_pdf(self):
        found = {d["stem"] for d in o.find_unextracted(slugs=["a", "b"])}
        self.assertEqual(found, {"scan", "other"})

    def test_failed_scan_not_picked_again(self):
        skip = self.docs["a"] / "scan.txt.skip"
        o.mark_failed(skip, "tesseract died")
        self.assertEqual(json.loads(skip.read_text())["reason"], "ocr_failed")
        found = {d["stem"] for d in o.find_unextracted(slugs=["a"])}
        self.assertNotIn("scan", found)


class FailureKind(unittest.TestCase):
    def test_machine_failures_are_retried(self):
        self.assertTrue(o.doc_specific("too short (3 chars)"))
        self.assertTrue(o.doc_specific("timeout (300s)"))
        self.assertTrue(o.doc_specific("exit 2: input file is not a valid PDF"))
        self.assertFalse(o.doc_specific("exit 3: ghostscript not found"))
        self.assertFalse(o.doc_specific("exit -9: "))


if __name__ == "__main__":
    unittest.main()
