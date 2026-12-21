"""transcribe.py makes no billed Whisper call without --paid.

    python3 -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from transforms import transcribe  # noqa: E402


class PaidGuard(unittest.TestCase):
    def test_one_and_batch_refuse_without_paid(self):
        for argv in (["one", "m1", "https://youtu.be/x"], ["batch", "b.json"]):
            with mock.patch.object(transcribe, "cmd_transcribe") as one, \
                    mock.patch.object(transcribe, "cmd_batch") as batch:
                with self.assertRaises(SystemExit) as e:
                    transcribe.main(argv)
                self.assertIn("--paid", str(e.exception.code))
                one.assert_not_called()
                batch.assert_not_called()

    def test_paid_runs(self):
        with mock.patch.object(transcribe, "cmd_batch") as batch:
            transcribe.main(["--paid", "batch", "b.json"])
        batch.assert_called_once()

    def test_list_needs_no_flag(self):
        with mock.patch.object(transcribe, "cmd_list") as lst:
            transcribe.main(["list"])
        lst.assert_called_once()


if __name__ == "__main__":
    unittest.main()
