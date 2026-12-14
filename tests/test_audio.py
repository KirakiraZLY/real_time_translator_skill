import io
import json
import unittest
from importlib.util import find_spec

from rtseg.cli import parser
from rtseg.segment import Output, Word

HAS_AUDIO = find_spec("numpy") and find_spec("av")


@unittest.skipUnless(HAS_AUDIO, "install .[asr] for audio tests")
class StreamTests(unittest.TestCase):
    def setUp(self):
        import numpy as np

        from rtseg.recognize import Stream

        self.frame = np.full(512, 0.1, dtype=np.float32)
        self.out = io.StringIO()
        args = parser().parse_args(["pcm", "--step-ms", "512", "--pause-ms", "320"])
        self.result = []
        self.session = Stream(
            args,
            Output(self.out, partials=True),
            lambda x, t: self.result,
            lambda x: float(x[0] > 0),
        )

    def finals(self):
        return [
            x["text"]
            for x in map(json.loads, self.out.getvalue().splitlines())
            if x["type"] == "final"
        ]

    def feed(self, n, level=1):
        for _ in range(n):
            self.session.feed(self.frame * level)

    def test_stable_prefix(self):
        self.result = [Word(0, 350, "First."), Word(350, 500, " Start")]
        self.feed(16)
        self.assertEqual(self.finals(), [])
        self.result = [Word(0, 350, "First."), Word(350, 900, " Revised")]
        self.feed(16)
        self.assertEqual(self.finals(), ["First."])
        self.result = [Word(350, 900, " Revised.")]
        self.feed(10, 0)
        self.session.finish()
        self.assertEqual(self.finals(), ["First.", "Revised."])

    def test_unstable(self):
        self.result = [Word(0, 320, "See."), Word(320, 500, " Hi")]
        self.feed(16)
        self.result = [Word(0, 350, "Sea."), Word(350, 1000, " Hi")]
        self.feed(16)
        self.assertEqual(self.finals(), [])
        self.session.finish()
        self.assertEqual(self.finals(), ["Sea.", "Hi"])

    def test_short_burst_and_silence(self):
        self.result = [Word(0, 100, "noise")]
        self.feed(5)
        self.feed(60, 0)
        self.session.finish()
        self.assertEqual(self.finals(), [])

    def test_window_is_bounded(self):
        self.session.cfg.max_ms = 2000
        self.feed(200)
        self.assertLess(self.session.now - self.session.start, 2000)

    def test_looping(self):
        from rtseg.recognize import looping

        self.assertTrue(looping("we go there " * 20))
        self.assertFalse(looping("Yes. Yes. I remember."))

    def test_pcm_residual(self):
        from rtseg.audio import blocks

        pieces = list(blocks([self.frame[:20], self.frame, self.frame]))
        self.assertEqual([len(p) for p in pieces], [512, 512, 20])
