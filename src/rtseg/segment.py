"""Sentence boundaries and event output, with no audio dependencies."""

import json
import re
from dataclasses import dataclass
from pathlib import Path

CLOSERS = "\"'”’」』】）)]»"
END = re.compile(r"""(?:[。！？!?]+|(?<!\.)\.(?!\.)|…+)[”’"’'」』】）)\]»]*$""")
SHORT = re.compile(
    r"(?:^|\s)(?:mr|mrs|ms|dr|prof|sr|jr|st|vs|fig|eq|no|e\.g|i\.e|z\.b|[a-z]|(?:[a-z]\.)+[a-z])\.$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Word:
    start: int
    end: int
    text: str  # Include original leading whitespace.


def joined(words):
    return "".join(w.text for w in words).strip()


def tokens(text, start, end):
    """Timestamp plain text proportionally. Native ASR uses actual word offsets."""
    if not (
        isinstance(text, str)
        and type(start) is int
        and type(end) is int
        and 0 <= start <= end
    ):
        raise ValueError("expected text and ordered, nonnegative integer times in ms")
    text = text.strip()
    # Separate CJK and sentence marks, keeping punctuation inside e.g. 3.14 and URLs.
    chunks = re.findall(
        r"""\s*(?:[^\s。！？!?…\u3400-\u9fff\u3040-\u30ff]+|[。！？!?…]+[”’"」』】）]*|[^\s])""",
        text,
    )
    pos, left = 0, start
    for chunk in chunks:
        pos += len(chunk)
        right = start + round((end - start) * pos / len(text))
        yield Word(left, right, chunk)
        left = right


def boundaries(words, pause_ms=650, limit=140):
    """Yield (exclusive word index, reason). Never consume an unfinished tail."""
    base = 0
    for i, w in enumerate(words, 1):
        text = joined(words[base:i])
        if not text:
            continue
        nxt = words[i] if i < len(words) else None
        if nxt and nxt.text.lstrip().startswith(tuple(CLOSERS + "。！？!?…")):
            continue
        bare = text.rstrip(CLOSERS)
        if END.search(text) and not SHORT.search(bare):
            yield i, "punctuation"
        elif nxt and nxt.start - w.end >= pause_ms:
            yield i, "pause"
        elif len(text) >= limit or (
            len(text) >= limit * 0.65 and bare.endswith((",", "，", ";", "；", "、"))
        ):
            yield i, "length"
        else:
            continue
        base = i


def open_txt(path):
    if not path:
        return None
    dest = Path(path).expanduser()
    if dest.suffix.lower() != ".txt":
        raise ValueError("--txt must point to a .txt file")
    dest.parent.mkdir(parents=True, exist_ok=True)
    needs_break = False
    if dest.exists() and dest.stat().st_size:
        with dest.open("rb") as check:
            if check.read(2) in (b"\xff\xfe", b"\xfe\xff"):
                raise ValueError("use a UTF-8 .txt file")
            check.seek(-1, 2)
            needs_break = check.read(1) not in (b"\n", b"\r")
    f = dest.open("a", encoding="utf-8", newline="\n")
    f._rt_needs_break = needs_break
    return f


def write_line(file, text):
    if getattr(file, "_rt_needs_break", False):
        file.write("\n")
        file._rt_needs_break = False
    file.write(" ".join(text.splitlines()).strip() + "\n")
    file.flush()


class Output:
    def __init__(self, stream, txt=None, partials=False, plain=False):
        self.stream, self.txt = stream, txt
        self.partials, self.plain = partials, plain
        self.seq = 1
        self.preview = ""

    def send(self, kind, words, reason, now):
        text = joined(words)
        if kind == "partial":
            if not self.partials or text == self.preview:
                return
            self.preview = text
        elif kind == "clear":
            if not self.preview:
                return
            self.preview = ""
        else:
            if not text:
                return
            self.preview = ""
            if self.txt:
                write_line(self.txt, text)
        data = {
            "type": kind,
            "id": self.seq,
            "start_ms": words[0].start if words else now,
            "end_ms": words[-1].end if words else now,
            "audio_ms": now,
            "text": text,
            "reason": reason,
        }
        if not self.plain:
            print(json.dumps(data, ensure_ascii=False), file=self.stream, flush=True)
        elif kind == "final":
            write_line(self.stream, text)
        if kind == "final":
            self.seq += 1

    def commit(self, words, reason, now, pause_ms, limit):
        start = 0
        for end, why in boundaries(words, pause_ms, limit):
            self.send("final", words[start:end], why, now)
            start = end
        if start < len(words):
            self.send("final", words[start:], reason, now)
        self.send("clear", [], "reset", now)
