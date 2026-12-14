"""rtseg terminal entry point. UTF-8 JSONL on stdout, diagnostics on stderr."""

import argparse
import json
import sys
from contextlib import ExitStack, closing
from pathlib import Path

from .segment import Output, open_txt, tokens

SAMPLE = [
    {"type": "partial", "text": "Dr. Lee measured", "start_ms": 0, "end_ms": 900},
    {
        "type": "final",
        "text": "Dr. Lee measured 3.14 volts. Is that correct?",
        "start_ms": 0,
        "end_ms": 3100,
    },
    {"type": "final", "text": "对。请继续。", "start_ms": 3400, "end_ms": 4700},
]


def text_stream(records, out, args):
    cursor = 0
    for obj in records:
        if not isinstance(obj, dict):
            raise TypeError("each line must be a JSON object")
        start, end = obj.get("start_ms", cursor), obj["end_ms"]
        words = list(tokens(obj["text"], start, end))
        if start < cursor:
            raise ValueError("input overlaps a finalized interval")
        kind = obj.get("type", "final")
        if kind == "partial":
            out.send("partial", words, "preview", end)
        elif kind == "final":
            out.commit(words, "upstream", end, args.pause_ms, args.max_chars)
            cursor = end
        else:
            raise ValueError("expected partial or final")
    out.send("clear", [], "reset", cursor)


def run_audio(args, out, stack):
    from . import audio

    if args.source == "devices":
        audio.devices()
        return
    from .recognize import LocalASR, Stream, Voice

    print("Loading local model...", file=sys.stderr)
    origin = round(args.offset * 1000)
    session = Stream(args, out, LocalASR(args), Voice(), origin)
    activity = None
    if args.source == "file":
        chunks = stack.enter_context(closing(audio.media(args.path, args.offset)))
    elif args.source == "pcm":
        chunks = audio.pcm()
    else:
        activity = audio.LiveActivity()
        chunks = stack.enter_context(
            audio.capture(
                args.source == "system",
                args.input_device,
                args.duration,
                activity=activity,
            )
        )
        print(
            f"Capturing {args.source}. Auto-stop after 5 minutes of silence. Press Ctrl+C to stop.",
            file=sys.stderr,
        )
    stop = origin + round(args.duration * 1000)
    try:
        for frame in audio.blocks(chunks):
            if args.duration:
                frame = frame[: max(0, stop - session.now) * 16]
            session.feed(frame)
            if args.duration and session.now >= stop:
                break
    except KeyboardInterrupt:
        print("Stopping; finalizing last phrase.", file=sys.stderr)
    session.finish()
    if activity is not None and activity.timed_out:
        print("Stopped after 5 minutes without sound.", file=sys.stderr)


def parser():
    p = argparse.ArgumentParser(
        prog="rtseg", description="Stream source sentences for your own translator."
    )
    p.add_argument(
        "source", choices=("demo", "stream", "file", "pcm", "mic", "system", "devices")
    )
    p.add_argument("path", type=Path, nargs="?", help="media for file mode")
    p.add_argument(
        "--txt",
        nargs="?",
        const="",
        metavar="PATH",
        help="append source sentences to a UTF-8 .txt file; omit PATH to prompt",
    )
    mode = p.add_mutually_exclusive_group()
    mode.add_argument(
        "--partials", action="store_true", help="include replaceable preview events"
    )
    mode.add_argument(
        "--plain",
        action="store_true",
        help="print confirmed source text instead of JSONL",
    )
    p.add_argument("--input-device", type=int, help="capture index from devices")
    p.add_argument(
        "--offset", type=float, default=0, help="file seek position (seconds)"
    )
    p.add_argument(
        "--duration",
        type=float,
        default=0,
        help="optional total seconds (0 = no cap); mic/system stop after 5 silent minutes",
    )
    p.add_argument(
        "--model", default="base", help="local faster-whisper directory or cached name"
    )
    p.add_argument(
        "--download", action="store_true", help="allow model download from Hugging Face"
    )
    p.add_argument("--language", default="auto", help="e.g. en, de, zh")
    p.add_argument("--hotwords", help="recognition hints, e.g. names")
    p.add_argument("--device", choices=["cpu", "cuda", "auto"], default="cpu")
    p.add_argument("--compute-type", default="default", help="e.g. int8 or float16")
    p.add_argument("--threshold", type=float, default=0.5, help="voice probability")
    p.add_argument(
        "--keep-uncertain",
        action="store_true",
        help="keep short, low-confidence ASR fragments",
    )
    p.add_argument(
        "--min-voice-ms", type=int, default=300, help="drop briefer isolated bursts"
    )
    p.add_argument(
        "--step-ms",
        type=int,
        default=1280,
        help="update interval; 0 disables previews and early commits",
    )
    p.add_argument(
        "--pause-ms", type=int, default=650, help="end after this much silence"
    )
    p.add_argument("--max-ms", type=int, default=9000, help="bound re-decoding window")
    p.add_argument(
        "--max-chars", type=int, default=140, help="soft sentence length limit"
    )
    return p


def main():
    p = parser()
    args = p.parse_args()
    for stream in (sys.stdout, sys.stdin):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    if args.txt == "":
        if args.source in ("stream", "pcm", "devices"):
            p.error(
                "--txt requires an explicit file path for pipe inputs; not usable with devices"
            )
        print("Output TXT path (append, UTF-8): ", end="", file=sys.stderr, flush=True)
        args.txt = sys.stdin.readline().strip().strip('"')
        if not args.txt:
            p.error("missing TXT output path")
    if args.source != "file" and (args.path or args.offset):
        p.error("path and --offset require file mode")
    if args.source == "file" and (not args.path or not args.path.is_file()):
        p.error("specify a local file")
    if (
        args.path
        and args.txt
        and Path(args.txt).expanduser().resolve() == args.path.resolve()
    ):
        p.error("TXT destination is the source file")
    if args.input_device is not None and args.source not in ("mic", "system"):
        p.error("--input-device requires mic or system")
    if args.source == "devices" and args.txt:
        p.error("devices does not produce transcripts")
    if (
        args.max_chars < 1
        or not 32 <= args.min_voice_ms < args.max_ms
        or not 100 <= args.pause_ms < args.max_ms
        or not 2000 <= args.max_ms <= 28000
        or args.step_ms < 0
        or not 0 < args.threshold < 1
        or not 0 <= args.offset < 1e8
        or not 0 <= args.duration < 1e8
    ):
        p.error("invalid window, threshold or duration; see --help")
    try:
        with ExitStack() as stack:
            txt = stack.enter_context(open_txt(args.txt)) if args.txt else None
            out = Output(sys.stdout, txt, args.partials, args.plain)
            if args.source == "demo":
                text_stream(SAMPLE, out, args)
            elif args.source == "stream":
                text_stream(
                    (json.loads(line) for line in sys.stdin if line.strip()), out, args
                )
            else:
                run_audio(args, out, stack)
        return 0
    except BrokenPipeError:
        return 1
    except KeyboardInterrupt:
        return 130
    except ImportError as exc:
        print(
            f"Missing audio dependency ({exc}). Install .[asr] or .[live].",
            file=sys.stderr,
        )
        return 2
    except (
        ValueError,
        KeyError,
        OSError,
        RuntimeError,
        OverflowError,
        TypeError,
    ) as exc:
        print(f"rtseg: {exc}", file=sys.stderr)
        return 2
