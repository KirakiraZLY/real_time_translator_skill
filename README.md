![A Bilibili video alongside a live translation window showing Korean speech and Chinese translations](examples/big_fat_fish.png)

*Korean speech with Chinese subtitles. A separate desktop harness translates and displays the sentences from Windows playback capture.*

# Real-time Translator Skill

**Local speech in. Committed sentences out. Your agent translates.**

[中文说明](README.zh-CN.md) · [Event contract](docs/protocol.md) · [Agent skill](skills/real-time-translator/SKILL.md) · [MIT](LICENSE)

Use a room microphone, a Windows playback endpoint, a recording, or your own recognizer. Get UTF-8 JSON lines for a harness and, optionally, a growing text file. No translation provider, account or API key is built in.

```text
mic / Windows loopback / file / PCM
         ↓
  16 kHz mono → speech detection → rolling local recognition
                                       ↓
external ASR ───────────────────→ sentence boundaries
                                       ├─ partial → replace preview
                                       └─ final   → append source TXT
                                                  → your agent → translated TXT
```

## Try it offline

From the repository root, in an activated Python 3.10+ virtual environment. Python 3.11 is a good starting point.

```sh
python -m pip install .
rtseg demo --partials --txt "out/source.txt"
```

This path needs no audio packages or models. The demo revises one preview and commits four sentences. Inspect the file while the process is running on a longer stream. Only confirmed sentences are appended. Choose a **new UTF-8 .txt path** for each session unless you want to append. Parent directories are created automatically. For an interactive prompt, put `--txt` at the end with no path, e.g. `rtseg mic --txt`. Pipe inputs need an explicit path.

## Use audio

```sh
python -m pip install ".[live]"
rtseg devices
rtseg file "talk.m4a" --model base --download --language en --plain --txt "out/talk.txt"
rtseg mic --model base --language en --txt "out/room.txt"
rtseg system --model base --language en --txt "out/online.txt"
```

- The first file command explicitly permits a model download. Substitute a directory containing a complete [faster-whisper](https://github.com/SYSTRAN/faster-whisper) model to stay local. Without `--download`, use a cached model or local directory. For file and pipe inputs only, install `".[asr]"`.
- `mic` uses the default input. `system` uses [Windows WASAPI loopback](https://learn.microsoft.com/en-us/windows/win32/coreaudio/loopback-recording) via [PyAudioWPatch](https://github.com/s0d3s/PyAudioWPatch). Select a specific matching device with `--input-device 4`. A playback endpoint can contain other applications. It may exclude your own microphone.
- On other systems, the microphone backend needs PortAudio. For playback capture use your own router and pipe signed 16-bit little-endian mono audio at 16 kHz into `rtseg pcm`.
- **Live capture has no fixed time limit by default.** Both `mic` and `system` stop after **5 consecutive minutes without sound**, including when a device sends no data. Any detected sound, including music or notifications, resets the timer. The detection threshold is −60 dBFS RMS on any channel. Continuous background noise can keep capture running.
- Press Ctrl+C to stop early or specify `--duration 60` for a 60-second limit. On exit, rtseg finalizes pending speech and closes the TXT file. The silence timeout does not apply to files or pipe inputs. Use `--offset 90` to seek in a file. No live audio is saved by rtseg.
- Begin on CPU. A compatible NVIDIA runtime can use `--device cuda --compute-type float16`. GPU drivers, CUDA libraries and model weights are separate dependencies.
- Use `--language en`, `de`, `zh` or another supported source language when known. Automatic detection on short windows can be unreliable. `--hotwords` supplies spelling hints.

## Connect a harness

Consume stdout as a continuous UTF-8 JSONL stream. Send each `final` to your translation worker once. For example:

```json
{"type":"final","id":1,"start_ms":0,"end_ms":1929,"audio_ms":3100,"text":"Dr. Lee measured 3.14 volts.","reason":"punctuation"}
```

For a transport check, run this **echo** example from the repository root. It intentionally echoes the input in place of a translation.

```sh
rtseg demo --partials --txt "out/source.txt" | rtseg-bridge --bilingual --txt "out/paired.txt" -- python examples/echo_agent.py
```

On Windows use CMD, a UTF-8 shell or a direct process pipe to avoid legacy PowerShell text re-encoding. Replace the command after `--` with a trusted adapter for your harness. It reads **one final JSON object on stdin** and prints just the translated text. Choose the target language in your adapter. Use a different path for each writer. Omit `--bilingual` to save only translations from the bridge.

The bridge starts one worker per sentence, in order. For low latency use a persistent JSONL consumer with a bounded queue. Keep translation off the recognition path. See [protocol and failure modes](docs/protocol.md).

Install [the skill folder](skills/real-time-translator) in a skill-aware host and make the executable available in that host's environment. A skill alone cannot grant device access or turn a turn-based chat into a continuous stream reader.

## How segmentation works

1. Convert audio to 32 ms frames. Carry Silero VAD state across frames, preserve up to 192 ms before onset and wait for a pause before flushing.
2. Decode a bounded window with local faster-whisper. By default, revisit active speech about every 1.28 seconds. Display tentative text with `--partials`.
3. Commit a sentence early when two consecutive hypotheses agree on its prefix, it has at least 400 ms of right context, and another token follows. Retire that prefix's audio. Punctuation rules protect common initials, abbreviations and decimal points.
4. Flush on silence or EOF. Cap long turns using a word timestamp when possible. Long sentences can produce several translation units. A final event is immutable within the stream, not a claim of linguistic correctness.

| Symptom | Setting to try | Trade-off |
| --- | --- | --- |
| Speakers pause mid-clause | Raise `--pause-ms` from 650 to 950 | Later finalization |
| Short replies disappear | Reduce `--min-voice-ms` from 300 or add `--keep-uncertain` | More false positives |
| Noise triggers speech | Raise `--threshold` from 0.5 | Quiet voices may be missed |
| CPU falls behind | Smaller model, larger `--step-ms`, or 0 for endpoint-only decoding | Fewer previews |
| Unbroken lectures | Lower `--max-ms` from 9000 or `--max-chars` from 140 | More mid-sentence cuts |

## Limits and privacy

This is windowed recognition. It can revise, omit, repeat or hallucinate words. Speaker separation, cross-talk recovery, simultaneous mic + playback mixing and an overlay UI are outside this version. File replay runs as fast as processing permits. Test live speed on the target hardware.

Get permission before processing a conversation. The ASR path runs locally. Review your downstream agent's retention and network settings before forwarding sensitive text. TXT and redirected stdout contain plaintext. Keep recordings, transcripts, model files and credentials outside version control.

## Development

```sh
python -m pip install -e ".[live]"
python -m unittest discover -s tests -v
```

Tests use synthetic signals and scripted hypotheses. No real microphone, private data, network or model download is needed during the tests. The core suite can also run with only the base install.

## Acknowledgments

Special thanks to **GPT-astra 6.3大人** for helping me build and test this project, especially the tricky part of deciding when a spoken sentence is ready to translate.

## License

MIT covers the code in this repository. Third-party libraries and model weights retain their own licenses.
