"""Bounded local re-decoding. Time is measured on the 16 kHz audio clock."""

from collections import deque

import numpy as np

from .segment import Word, boundaries, joined, tokens

FRAME = 512  # Silero v6 consumes 32 ms per step.


class Voice:
    def __init__(self):
        from faster_whisper.vad import get_vad_model

        # This stateful ONNX interface is tied to faster-whisper 1.2.1.
        self.session = get_vad_model().session
        self.h = np.zeros((1, 1, 128), dtype=np.float32)
        self.c = np.zeros_like(self.h)
        self.history = np.zeros(64, dtype=np.float32)

    def __call__(self, frame):
        x = np.concatenate((self.history, frame))[None, :]
        self.history = frame[-64:].copy()
        prob, self.h, self.c = self.session.run(
            None, {"input": x, "h": self.h, "c": self.c}
        )
        return float(prob.flat[0])


def looping(text):
    """Flag degenerate multi-repeat hypotheses, not ordinary doubled words."""
    chars = "".join(text.casefold().split())
    for width in range(1, min(32, len(chars) // 5) + 1):
        unit = chars[-width:]
        repeats = 1
        while chars.endswith(unit * (repeats + 1)):
            repeats += 1
        if repeats >= 5 and width * repeats >= max(24, len(chars) * 0.6):
            return True
    return False


class LocalASR:
    def __init__(self, args):
        from faster_whisper import WhisperModel

        self.model = WhisperModel(
            args.model,
            device=args.device,
            compute_type=args.compute_type,
            local_files_only=not args.download,
        )
        self.lang = None if args.language == "auto" else args.language
        self.terms = args.hotwords
        self.keep_uncertain = args.keep_uncertain

    def __call__(self, audio, begin):
        segments, _ = self.model.transcribe(
            audio,
            task="transcribe",
            language=self.lang,
            beam_size=1,
            word_timestamps=True,
            condition_on_previous_text=False,
            temperature=0,
            hotwords=self.terms,
            vad_filter=False,
            max_new_tokens=min(400, 24 + int(len(audio) / 16000 * 16)),
        )
        end = begin + len(audio) // 16
        last = begin
        for seg in segments:
            if looping(seg.text) or seg.compression_ratio > 2.6:
                continue
            if seg.no_speech_prob > 0.65 and seg.avg_logprob < -0.75:
                continue
            if (
                not self.keep_uncertain
                and seg.end - seg.start < 0.9
                and seg.avg_logprob < -0.70
            ):
                continue
            if not seg.words:
                until = max(last, min(end, begin + round(seg.end * 1000)))
                for i, w in enumerate(tokens(seg.text, last, until)):
                    yield Word(w.start, w.end, (" " if not i else "") + w.text)
                last = until
                continue
            for w in seg.words:
                a = max(last, min(end, begin + round(w.start * 1000)))
                last = max(a, min(end, begin + round(w.end * 1000)))
                yield Word(a, last, w.word)


class Stream:
    """One current hypothesis. Retire committed audio instead of re-emitting it."""

    def __init__(self, args, output, decode, voice, origin=0):
        self.cfg, self.out = args, output
        self.decode, self.voice = decode, voice
        self.now = origin
        self.pre = deque(maxlen=6)
        self.parts = []
        self.reset()

    def reset(self):
        self.parts.clear()
        self.pre.clear()
        self.previous = []
        self.voiced = self.quiet = self.elapsed = 0
        self.start = self.now

    def feed(self, frame):
        if not len(frame):
            return
        self.now += len(frame) // 16
        if len(frame) < FRAME:
            frame = np.pad(frame, (0, FRAME - len(frame)))
        prob = self.voice(frame)
        active = (
            prob >= self.cfg.threshold * (0.7 if self.parts else 1)
            and np.mean(frame * frame) >= 1.0e-7
        )
        if not self.parts:
            if not active:
                self.pre.append(frame)
                return
            self.start = max(self.start, self.now - 32 * (1 + len(self.pre)))
            self.parts.extend(self.pre)
            self.pre.clear()

        self.parts.append(frame)
        self.elapsed += 32
        if active:
            self.quiet = 0
            self.voiced += 32
        else:
            self.quiet += 32

        if self.quiet >= self.cfg.pause_ms:
            self.finish("pause")
        elif self.now - self.start >= self.cfg.max_ms:
            self.decode_window(force=True)
        elif (
            self.cfg.step_ms
            and self.elapsed >= self.cfg.step_ms
            and self.voiced >= self.cfg.min_voice_ms
        ):
            self.decode_window()

    def finish(self, why="eof"):
        if self.parts and self.voiced >= self.cfg.min_voice_ms:
            self.decode_window(final=why)
        else:
            self.out.send("clear", [], "reset", self.now)
            self.reset()

    def decode_window(self, final=None, force=False):
        self.elapsed = 0
        audio = np.concatenate(self.parts)[: (self.now - self.start) * 16]
        words = list(self.decode(audio, self.start))
        args = self.cfg.pause_ms, self.cfg.max_chars
        if final:
            self.out.commit(words, final, self.now, *args)
            self.reset()
            return

        # A period at the live edge is often a guess. Require two matching
        # snapshots, a 400 ms guard and new speech after the proposed cut.
        cut = 0
        for i, _ in boundaries(words, *args):
            if i >= len(words) or words[i - 1].end > self.now - 400:
                break
            if (
                joined(words[:i]).casefold() == joined(self.previous[:i]).casefold()
                and len(self.previous) >= i
            ):
                cut = i

        if force and not cut:
            # Prefer a decoded word boundary; keep the trailing audio for context.
            eligible = [
                i
                for i, w in enumerate(words, 1)
                if self.start + 500 <= w.end <= self.now - 600
            ]
            cut = eligible[-1] if eligible else len(words)

        if cut and words[cut - 1].end > self.start:
            end = words[cut - 1].end
            self.out.commit(
                words[:cut], "window" if force else "stable", self.now, *args
            )
            tail = audio[(end - self.start) * 16 :].copy()
            quiet = self.quiet
            self.reset()
            if len(tail):
                self.parts.append(tail)
                self.start = end
                self.quiet = min(quiet, self.now - end)
                self.voiced = self.now - end - self.quiet
            words = words[cut:]
        elif force:
            self.out.commit(words, "window", self.now, *args)
            self.reset()
            return
        self.previous = words
        self.out.send("partial" if words else "clear", words, "preview", self.now)
