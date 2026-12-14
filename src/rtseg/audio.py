"""Capture is explicit. Never fall back from loopback to a microphone."""

import sys
from contextlib import contextmanager
from queue import Empty, Full, Queue
from threading import Event
from time import monotonic

import av
import numpy as np


def blocks(chunks):
    pending = np.empty(0, dtype=np.float32)
    for part in chunks:
        buf = np.concatenate((pending, part))
        end = len(buf) // 512 * 512
        for i in range(0, end, 512):
            yield buf[i : i + 512].copy()
        pending = buf[end:].copy()
    if pending.size:
        yield pending


def pcm():
    read = getattr(sys.stdin.buffer, "read1", sys.stdin.buffer.read)
    carry = b""
    while True:
        data = read(4096)
        if not data:
            if carry:
                raise ValueError("truncated s16le sample")
            return
        data = carry + data
        n = len(data) - len(data) % 2
        carry = data[n:]
        yield np.frombuffer(data[:n], dtype="<i2").astype(np.float32) / 32768


def resample(frames):
    converter = av.AudioResampler(format="fltp", layout="mono", rate=16000)
    for frame in frames:
        for out in converter.resample(frame):
            yield out.to_ndarray()[0]
    for out in converter.resample(None):
        yield out.to_ndarray()[0]


def media(path, offset):
    with av.open(str(path)) as container:
        if not container.streams.audio:
            raise ValueError("no audio stream in input")
        if offset:
            container.seek(int(offset * av.time_base))

        def frames():
            for frame in container.decode(audio=0):
                if offset and frame.time is not None and frame.time < offset:
                    continue
                yield frame

        yield from resample(frames())


def devices():
    if sys.platform == "win32":
        import pyaudiowpatch as pa

        with pa.PyAudio() as host:
            for d in host.get_device_info_generator():
                if d["maxInputChannels"]:
                    name = "system" if d.get("isLoopbackDevice") else "mic"
                    print(d["index"], name, d["name"])
    else:
        import sounddevice as sd

        print(sd.query_devices())


def read_queue(q, failed, channels, rate, deadline=None):
    last = monotonic()
    while deadline is None or monotonic() < deadline:
        if failed.is_set():
            raise RuntimeError(
                "input overflow: reduce model size or increase --step-ms"
            )
        try:
            data = q.get(timeout=0.2)
        except Empty:
            if monotonic() - last > 30:
                raise RuntimeError(
                    "no audio received for 30s; check playback and device"
                )
            continue
        last = monotonic()
        x = np.frombuffer(data, dtype="<i2").reshape(-1, channels)
        mono = x.astype(np.float32).mean(axis=1) / 32768
        frame = av.AudioFrame.from_ndarray(mono[None, :], format="fltp", layout="mono")
        frame.sample_rate = rate
        yield frame


@contextmanager
def capture(system, index, duration=0):
    deadline = monotonic() + duration if duration else None
    q, failed = Queue(maxsize=300), Event()  # about 15s at 50 ms per block

    def push(data, overflow):
        if overflow:
            failed.set()
        try:
            q.put_nowait(bytes(data))
        except Full:
            failed.set()

    if sys.platform == "win32":
        import pyaudiowpatch as pa

        with pa.PyAudio() as host:
            if index is not None:
                d = host.get_device_info_by_index(index)
            elif system:
                d = host.get_default_wasapi_loopback()
            else:
                d = host.get_default_input_device_info()
            if bool(d.get("isLoopbackDevice")) != system or not d["maxInputChannels"]:
                raise ValueError("wrong capture device type: see rtseg devices")
            channels, rate = int(d["maxInputChannels"]), int(d["defaultSampleRate"])

            def callback(data, count, times, status):
                push(data, status & pa.paInputOverflow)
                return None, pa.paContinue

            stream = host.open(
                format=pa.paInt16,
                channels=channels,
                rate=rate,
                input=True,
                input_device_index=d["index"],
                frames_per_buffer=rate // 20,
                stream_callback=callback,
            )
            try:
                yield resample(read_queue(q, failed, channels, rate, deadline))
            finally:
                stream.close()
    else:
        if system:
            raise ValueError(
                "system mode requires Windows. Pipe 16 kHz mono PCM on other platforms."
            )
        import sounddevice as sd

        rate = int(sd.query_devices(index, "input")["default_samplerate"])

        def callback(data, count, times, status):
            push(data, status.input_overflow)

        with sd.RawInputStream(
            device=index,
            channels=1,
            samplerate=rate,
            dtype="int16",
            blocksize=rate // 20,
            callback=callback,
        ):
            yield resample(read_queue(q, failed, 1, rate, deadline))
