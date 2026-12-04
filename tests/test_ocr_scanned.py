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


class Priority(unittest.TestCase):
    def test_housing_first_then_newest(self):
        docs = [{"stem": "1-2-Amendment_1", "date": "2026-05-01"},
                {"stem": "1-3-Zoning_Ordinance", "date": "2024-01-01"},
                {"stem": "1-4-Resolution", "date": "2026-09-01"},
                {"stem": "1-5-CEQA_Exemption", "date": "2025-01-01"}]
        self.assertEqual([d["stem"] for d in o.priority_first(docs)],
                         ["1-5-CEQA_Exemption", "1-3-Zoning_Ordinance",
                          "1-4-Resolution", "1-2-Amendment_1"])


class RedownloadKeepsScans(unittest.TestCase):
    """A re-download with no text layer keeps the PDF, so OCR can reach it."""

    def test_scan_pdf_kept_for_ocr(self):
        import importlib
        try:
            rd = importlib.import_module("redownload_skipped")
        except Exception as exc:  # scraper deps missing in a bare env
            self.skipTest(f"redownload_skipped not importable: {exc}")
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "1-2-scan.txt").write_text("")
            (d / "1-2-scan.txt.skip").write_text(json.dumps({"reason": "too_short"}))

            def fake_download(url, dest):
                Path(dest).write_bytes(b"%PDF-1.4 image only")
                return True

            with mock.patch.object(rd, "DOC_DIR", d), \
                    mock.patch.object(rd, "get_attachment_url", lambda m, f: "http://x/1.pdf"), \
                    mock.patch.object(rd, "download_pdf", fake_download), \
                    mock.patch.object(rd, "extract_text", lambda p: "  "):
                result = rd.redownload_and_extract(
                    {"fname": "1-2-scan.txt", "stem": "1-2-scan", "mid": "1"})
            self.assertEqual(result, "kept")
            self.assertTrue((d / "1-2-scan.pdf").exists())
            self.assertTrue((d / "1-2-scan.txt.skip").exists())


if __name__ == "__main__":
    unittest.main()
