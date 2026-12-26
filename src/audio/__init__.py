"""Stream the first audio track through FFmpeg, keeping a bounded PCM window."""

from pathlib import Path

from src.core import Cancelled

RATE = 16000


def windows(path, cancel, seconds=1200):
    import av
    import numpy as np

    source = Path(path).resolve(strict=True)
    if not source.is_file() or str(source).startswith("\\\\"):
        raise ValueError("Выберите файл на локальном диске")
    with av.open(str(source), options={"protocol_whitelist": "file"}) as media:
        if not media.streams.audio:
            raise ValueError("Нет звуковой дорожки")
        track = media.streams.audio[0]
        duration = float(
            track.duration * track.time_base if track.duration else (media.duration or 0) / av.time_base
        )
        resample = av.AudioResampler(format="s16", layout="mono", rate=RATE)
        data = bytearray()
        start = 0

        def frames():
            for frame in media.decode(track):
                if cancel.is_set():
                    raise Cancelled()
                frame.pts = None
                yield from resample.resample(frame)
            yield from resample.resample(None)

        for frame in frames():
            data.extend(frame.to_ndarray().tobytes())
            if len(data) >= seconds * RATE * 2:
                # Cut near a pause within the last five seconds.
                end = seconds * RATE
                tail = np.frombuffer(data, np.int16, 5 * RATE, 2 * (end - 5 * RATE)).astype("f")
                quiet = np.argmin(np.mean(tail.reshape(-1, 1600) ** 2, axis=1))
                cut = int(end - 5 * RATE + 1600 * quiet + 800)
                yield (
                    start / RATE,
                    np.frombuffer(data[: 2 * cut], np.int16).astype("f") / 32768,
                    duration,
                )
                del data[: 2 * cut]
                start += cut
        if data:
            yield start / RATE, np.frombuffer(data, np.int16).astype("f") / 32768, duration
        elif not start:
            raise ValueError("Пустая звуковая дорожка")


def fingerprint(path):
    import hashlib

    source = Path(path).resolve()
    st = source.stat()
    return hashlib.sha256(f"{source}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()


class Peaks:
    """Streaming RMS blocks shared by transcription and the editor."""

    def __init__(self, duration):
        from math import ceil

        import numpy as np

        self.block = max(320, ceil(duration * RATE / 180000))
        self.partial = np.empty(0, dtype=np.float32)
        self.chunks = []

    def add(self, audio):
        import numpy as np

        samples = np.concatenate((self.partial, audio)) if len(self.partial) else audio
        n = len(samples) // self.block * self.block
        if n:
            frames = samples[:n].reshape(-1, self.block)
            self.chunks.append(np.sqrt(np.einsum("ij,ij->i", frames, frames) / self.block))
        self.partial = samples[n:].copy()

    def values(self):
        import numpy as np

        chunks = self.chunks.copy()
        if len(self.partial):
            chunks.append(np.array([np.sqrt(np.mean(self.partial**2))]))
        return np.concatenate(chunks)

    def cache(self, key):
        import logging
        import tempfile

        from src.core import DATA

        try:
            folder = DATA / "cache"
            with tempfile.TemporaryDirectory(dir=folder) as tmp:
                out = Path(tmp) / "peaks"
                self.values().astype("<f4").tofile(out)
                out.replace(folder / f"wave-{key}.f32")
            for old in sorted(folder.glob("wave-*.f32"), key=lambda p: p.stat().st_mtime, reverse=True)[
                100:
            ]:
                old.unlink(missing_ok=True)
        except OSError:
            logging.exception("Waveform cache unavailable")
