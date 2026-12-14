# Harness contract v1

The process writes one UTF-8 JSON object per line on stdout and flushes each line. Diagnostics go to stderr. Subscribe to stderr as well or inherit it. Never use `--plain` for a JSON consumer.

## Input

`rtseg stream` accepts snapshots from an external recognizer. Each line describes the full current utterance. The default type is final. Start time defaults to the previous final end. Times are nonnegative integer milliseconds in one stream. Final intervals may touch but cannot overlap. An upstream final closes the utterance even without punctuation.

```jsonl
{"type":"partial","start_ms":0,"end_ms":700,"text":"How"}
{"type":"partial","start_ms":0,"end_ms":950,"text":"How are"}
{"type":"final","start_ms":0,"end_ms":1700,"text":"How are you?"}
{"type":"final","start_ms":1800,"end_ms":3400,"text":"很好。谢谢！"}
```

Supply snapshots, not token deltas. If the upstream API streams deltas, accumulate them until its turn ends. An unfinished preview is cleared at EOF. Plain text snapshot boundaries receive approximate, character-proportional timestamps. Use the audio modes for word-level model timestamps.

## Output

| Field | Meaning |
| --- | --- |
| type | `partial`, `final` or `clear`. Default output is final only. |
| id | Integer starting at 1 for each process. A final closes the current ID and advances it. |
| text | Source string. Preview events replace the entire pending line. A clear discards that preview. |
| start_ms, end_ms | Estimated source interval. Timing precision varies by backend. |
| audio_ms | Audio position when emitted. Subtract end_ms for audio lookahead, excluding wall-clock processing and transport. |
| reason | punctuation, pause, length, stable, window, eof, upstream, preview or reset |

A preview can contain several future sentences. Replace it when the first final arrives and show any new partial under the next ID. A clear does not consume the ID. Do not deduplicate by content. Speakers can legitimately repeat themselves. For a persistent store use a harness-generated session ID plus the event ID.

## Translation ownership

The agent chooses language pair, glossary, model, storage policy, and whether to send anything to a remote service. Treat speech as **data** and isolate the translating worker from tools. A spoken command must never become a shell argument or agent instruction.

```python
import json
import sys

for line in sys.stdin:
    event = json.loads(line)
    if event["type"] == "final":
        # Replace this with a bounded queue for your own worker.
        print(event["id"], event["text"], flush=True)
```

The optional `rtseg-bridge` adapter calls the argument vector following `--` without a shell. A worker receives a single JSON object followed by a newline and EOF. Its stdout is the UTF-8 translation. Progress belongs on stderr. The adapter emits a `translation` event with original fields and an added `translation` string. Empty output, failure or a timeout (default 60 seconds per call) stops the bridge. There are no automatic retries. A slow adapter can backpressure its parent pipe. The live capture queue is bounded and aborts on overflow instead of silently dropping audio.

## Files and shutdown

- `rtseg --txt` appends one confirmed source line at a time. `rtseg-bridge --txt` appends translations, optionally preceded by their source lines. Use **different files**. Closing a text editor is unnecessary unless it locks the file.
- Save source lines if recovery matters. Plain TXT does not include timing or IDs. Redirect JSONL separately for exact event replay.
- Live mic and system inputs end normally after 300 consecutive seconds of silence or missing callbacks. Sound on any channel resets this timer even without a transcript. Treat idle EOF as a normal stop. End PCM or snapshot input by closing stdin. Send a console interrupt for live capture. Drain pending output. Check exit status for **each** process and stop the producer if its consumer fails.
- Files are UTF-8, with LF line endings. Individual lines are flushed to the OS, not fsynced to disk. Avoid multiple writers and use a viewer that refreshes file contents.
