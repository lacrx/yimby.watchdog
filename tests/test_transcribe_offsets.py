"""Whisper chunk times are shifted by where the chunk starts in the meeting.

    python3 -m unittest discover -s tests -v
"""
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from transforms import transcribe  # noqa: E402


class Offsets(unittest.TestCase):
    def test_segments_carry_chunk_start(self):
        seg = types.SimpleNamespace(start=1.0, end=2.0, text=" hi")
        client = mock.MagicMock()
        client.audio.transcriptions.create.return_value = types.SimpleNamespace(segments=[seg])
        fake_openai = types.SimpleNamespace(OpenAI=lambda api_key: client)
        with tempfile.TemporaryDirectory() as d:
            chunks = []
            for i in range(3):
                p = Path(d) / f"c{i}.mp3"
                p.write_bytes(b"x")
                chunks.append((p, i * 1500))
            with mock.patch.dict(sys.modules, {"openai": fake_openai}), \
                    mock.patch.dict("os.environ", {"OPENAI_API_KEY": "test"}), \
                    mock.patch.object(transcribe, "split_audio", return_value=chunks):
                out = transcribe.transcribe_audio(Path(d) / "all.mp3")
        self.assertEqual([s["start"] for s in out], [1.0, 1501.0, 3001.0])

    def test_small_file_is_one_chunk_at_zero(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a.mp3"
            p.write_bytes(b"x")
            self.assertEqual(transcribe.split_audio(p), [(p, 0)])


if __name__ == "__main__":
    unittest.main()
