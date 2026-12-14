"""Optional adapter for user-owned, single-request stdin translation commands."""

import argparse
import json
import subprocess
import sys
from contextlib import nullcontext

from .segment import open_txt, write_line


def bridge(rows, command, timeout, dest, bilingual, output):
    for row in rows:
        if not row.strip():
            continue
        event = json.loads(row)
        if event["type"] != "final":
            continue
        # Never interpolate recognized speech into a shell or into command arguments.
        result = subprocess.run(
            command,
            input=json.dumps(event, ensure_ascii=False) + "\n",
            encoding="utf-8",
            stdout=subprocess.PIPE,
            timeout=timeout,
            check=True,
            shell=False,
        )
        translation = result.stdout.strip()
        if not translation:
            raise ValueError(f"empty translation for event {event['id']}")
        if dest:
            if bilingual:
                write_line(dest, event["text"])
            write_line(dest, translation)
        print(
            json.dumps(
                {**event, "type": "translation", "translation": translation},
                ensure_ascii=False,
            ),
            file=output,
            flush=True,
        )


def main():
    parser = argparse.ArgumentParser(prog="rtseg-bridge", description=__doc__)
    parser.add_argument("--txt", help="append translations to a separate .txt file")
    parser.add_argument(
        "--bilingual", action="store_true", help="include source lines in TXT"
    )
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("command", nargs=argparse.REMAINDER, help="-- COMMAND [ARG...]")
    args = parser.parse_args()
    cmd = args.command
    if cmd[:1] == ["--"]:
        cmd = cmd[1:]
    if not cmd or args.timeout <= 0:
        parser.error("supply a positive timeout and a trusted command after --")
    for stream in (sys.stdin, sys.stdout):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    try:
        with open_txt(args.txt) if args.txt else nullcontext() as dest:
            bridge(sys.stdin, cmd, args.timeout, dest, args.bilingual, sys.stdout)
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        print(f"rtseg-bridge: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
