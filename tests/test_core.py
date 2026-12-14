import io
import json
import sys
import tempfile
import unittest
from itertools import pairwise
from pathlib import Path

from rtseg.bridge import bridge
from rtseg.cli import parser, text_stream
from rtseg.segment import Output, Word, boundaries, open_txt, tokens

ROOT = Path(__file__).resolve().parents[1]


def events(text):
    out = io.StringIO()
    text_stream(
        [{"text": text, "end_ms": 4000}], Output(out), parser().parse_args(["stream"])
    )
    return [json.loads(line) for line in out.getvalue().splitlines()]


class SegmentationTests(unittest.TestCase):
    def test_sentence_boundaries(self):
        for phrase, expected in [
            ("Dr. Lee used 3.14 mg. Next?", ["Dr. Lee used 3.14 mg.", "Next?"]),
            ("One e.g. a cat. And B. Jones.", ["One e.g. a cat.", "And B. Jones."]),
            ("「来了吗？」到了！A test.", ["「来了吗？」", "到了！", "A test."]),
            ("Schön. Wie geht es dir?", ["Schön.", "Wie geht es dir?"]),
            ("", []),
        ]:
            with self.subTest(phrase=phrase):
                result = events(phrase)
                self.assertEqual([v["text"] for v in result], expected)
                self.assertTrue(
                    all(b["start_ms"] >= a["end_ms"] for a, b in pairwise(result))
                )

    def test_length_preserves_text(self):
        text = "我喜欢这样的春天" * 50
        data = events(text)
        self.assertGreater(len(data), 1)
        self.assertEqual("".join(e["text"] for e in data), text)

    def test_timestamp_pause(self):
        words = [Word(0, 500, "Hello"), Word(1200, 1500, " world")]
        self.assertEqual(list(boundaries(words)), [(1, "pause")])

    def test_replacements_and_cancellation(self):
        out = io.StringIO()
        text_stream(
            [
                {"type": "partial", "text": "wrong", "end_ms": 200},
                {"type": "partial", "text": "wrong", "end_ms": 300},
                {"type": "partial", "text": "right", "end_ms": 400},
                {"text": "Right!", "end_ms": 600},
                {"type": "partial", "text": "uncertain", "end_ms": 1200},
            ],
            Output(out, partials=True),
            parser().parse_args(["stream"]),
        )
        emitted = [json.loads(s) for s in out.getvalue().splitlines()]
        self.assertEqual(
            [(e["type"], e["id"]) for e in emitted],
            [
                ("partial", 1),
                ("partial", 1),
                ("final", 1),
                ("partial", 2),
                ("clear", 2),
            ],
        )

    def test_bad_time(self):
        with self.assertRaises(ValueError):
            list(tokens("bad", 1000, 500))

    def test_utf8_append_and_live_flush(self):
        with tempfile.TemporaryDirectory() as d:
            file = Path(d) / "原文 空格.txt"
            file.write_bytes("历史".encode())
            with open_txt(file) as f:
                o = Output(io.StringIO(), f, True)
                words = [Word(10, 200, "当前")]
                o.send("partial", words, "preview", 200)
                self.assertEqual(file.read_bytes(), "历史".encode())
                o.send("final", words, "pause", 900)
                self.assertEqual(file.read_bytes(), "历史\n当前\n".encode())
                o.send("final", words, "pause", 2000)
                self.assertEqual(file.read_bytes(), "历史\n当前\n当前\n".encode())

    def test_wrong_extension(self):
        with self.assertRaises(ValueError):
            open_txt("reject.wav")

    def test_agent_receives_only_final_as_data(self):
        out = io.StringIO()
        content = '今天天气如何？ "$(echo hello)" & 1'
        items = [
            json.dumps({"type": kind, "id": 1, "text": content})
            for kind in ("partial", "clear", "final")
        ]
        txt = io.StringIO()
        bridge(
            items,
            [sys.executable, str(ROOT / "examples" / "echo_agent.py")],
            10,
            txt,
            True,
            out,
        )
        self.assertEqual(json.loads(out.getvalue())["translation"], "[echo] " + content)
        self.assertEqual(txt.getvalue().splitlines(), [content, "[echo] " + content])
