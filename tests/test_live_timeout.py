"""Exercise live capture with a virtual wall clock and no audio hardware."""

import io
import unittest
from importlib.util import find_spec
from queue import Empty
from threading import Event
from unittest.mock import patch

HAS_AUDIO = find_spec("numpy") and find_spec("av")


class FakeInput:
    """Timestamped input packets. Time advances only when a read would block."""

    def __init__(self, packets):
        self.now = 0.0
        self.packets = iter(packets)
        self.pending = next(self.packets, None)

    def get(self, timeout):
        if self.pending and self.pending[0] <= self.now + timeout:
            self.now, data = self.pending
            self.pending = next(self.packets, None)
            return self.now, data
        self.now += timeout
        raise Empty


@unittest.skipUnless(HAS_AUDIO, "install .[asr] for audio tests")
class LiveTimeoutTests(unittest.TestCase):
    def simulate(self, packets, deadline=None, should_stop=None):
        from rtseg import audio

        q = FakeInput(packets)
        with patch.object(audio, "monotonic", side_effect=lambda: q.now):
            activity = audio.LiveActivity()
            for frame in audio.read_queue(
                q,
                Event(),
                2,
                16000,
                deadline,
                activity=activity,
                should_stop=should_stop,
            ):
                self.assertGreater(frame.samples, 0)
        return q.now, activity

    def test_missing_callbacks_end_normally_at_five_minutes(self):
        time, activity = self.simulate([])
        self.assertAlmostEqual(time, 300)
        self.assertTrue(activity.timed_out)
        self.assertEqual(activity.frames, 0)

    def test_silence_and_low_level_noise_do_not_reset_clock(self):
        import numpy as np

        quiet = np.full((100, 2), 3, dtype="<i2").tobytes()
        time, activity = self.simulate(
            [(1, bytes(400)), (55, quiet), (299.9, bytes(400))]
        )
        self.assertAlmostEqual(time, 300)
        self.assertEqual(activity.frames, 3)
        self.assertEqual(activity.sound, 0)

    def test_sound_restarts_timer_and_can_pass_fifteen_minutes(self):
        import numpy as np

        # Opposite phases should count as sound even when the downmix cancels.
        tone = np.array([[5000, -5000]] * 800, dtype="<i2").tobytes()
        times = [299.9, 599, 895, 1180]
        time, activity = self.simulate([(t, tone) for t in times])
        self.assertEqual(activity.sound, 4)
        self.assertAlmostEqual(time, 1480)
        self.assertTrue(activity.timed_out)

    def test_user_stop_and_duration_take_priority(self):
        time, activity = self.simulate([], deadline=10)
        self.assertAlmostEqual(time, 10, delta=0.21)
        self.assertFalse(activity.timed_out)
        time, activity = self.simulate([], should_stop=lambda: True)
        self.assertEqual(time, 0)
        self.assertFalse(activity.timed_out)

    def test_pending_audio_flushed_when_callbacks_disappear(self):
        from rtseg import audio
        from rtseg.cli import parser
        from rtseg.recognize import Stream
        from rtseg.segment import Output, Word

        args = parser().parse_args(["system"])
        out = io.StringIO()
        stream = Stream(
            args,
            Output(out, plain=True),
            lambda data, t: [Word(0, 500, "last words")],
            lambda samples: float(samples[0] > 0),
        )
        q = FakeInput([(0, b"\x00\x10" * 8000)])
        with patch.object(audio, "monotonic", side_effect=lambda: q.now):
            frames = audio.read_queue(q, Event(), 1, 16000, deadline=2)
            for part in audio.blocks(audio.resample(frames)):
                stream.feed(part)
        self.assertEqual(out.getvalue(), "last words\n")
        stream.finish()
        self.assertEqual(out.getvalue(), "last words\n")
