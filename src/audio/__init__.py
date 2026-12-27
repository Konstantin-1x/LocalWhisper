"""Stream the first audio track through FFmpeg, keeping a bounded PCM window."""

from pathlib import Path

from src.core import Cancelled

RATE = 16000


def anchor(audio, offset, boundary):
    """Hash the last second of decoded PCM before a checkpoint."""
    from hashlib import sha256

    end = round((boundary - offset) * RATE)
    if end >= RATE:
        return sha256(audio[end - RATE : end]).hexdigest()
    return None


class _SeekFailed(Exception):
    pass


def _seek_frames(media, track, cancel, second):
    """Start on an integral second to preserve the resampler's phase."""
    import av

    if media.format.name not in ("wav", "flac") or track.start_time not in (0, None):
        raise _SeekFailed
    sr = track.codec_context.sample_rate
    if not sr or not track.time_base:
        raise _SeekFailed
    media.seek(int((second - 1) / track.time_base), stream=track)
    frames = media.decode(track)
    for frame in frames:
        if cancel.is_set():
            raise Cancelled()
        if frame.pts is None or not frame.time_base or frame.sample_rate != sr:
            raise _SeekFailed
        start = frame.pts * frame.time_base * sr
        if start.denominator != 1:
            raise _SeekFailed
        skip = second * sr - int(start)
        if skip < 0:
            raise _SeekFailed
        if skip >= frame.samples:
            continue
        if skip:
            stride = 1 if frame.format.is_planar else len(frame.layout.channels)
            frame = av.AudioFrame.from_ndarray(
                frame.to_ndarray()[:, skip * stride :].copy(),
                format=frame.format.name,
                layout=frame.layout.name,
            )
            frame.sample_rate = sr
        yield frame
        yield from frames
        return
    raise _SeekFailed


def windows(path, cancel, seconds=1200, *, resume=None):
    if resume and resume.get("anchor") and resume["duration"] >= 4:
        import av

        stream = _windows(path, cancel, seconds, resume)
        try:
            first = next(stream)
        except (StopIteration, _SeekFailed, av.FFmpegError, ValueError, OverflowError):
            stream.close()
        else:
            yield first
            del first
            yield from stream
            return
    yield from _windows(path, cancel, seconds, None)


def _windows(path, cancel, seconds, resume):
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
        start = round(resume["duration"] * RATE) if resume else 0
        second = start // RATE - 2
        verify = start - second * RATE if resume else 0
        remaining = (
            round(resume["window_end"] * RATE) - start if resume and resume.get("window_end") else 0
        )
        if not 0 <= remaining <= seconds * RATE:
            raise _SeekFailed

        def samples(count):
            # Convert directly from the buffer and scale in place before yielding.
            chunk = np.frombuffer(data, np.int16, count).astype("f")
            chunk *= 1 / 32768
            del data[: 2 * count]
            return chunk

        def frames():
            source_frames = _seek_frames(media, track, cancel, second) if resume else media.decode(track)
            for frame in source_frames:
                if cancel.is_set():
                    raise Cancelled()
                frame.pts = None
                yield from resample.resample(frame)
            yield from resample.resample(None)

        for frame in frames():
            data.extend(frame.to_ndarray().tobytes())
            if verify:
                if len(data) < 2 * verify:
                    continue
                prefix = (
                    np.frombuffer(data[2 * (verify - RATE) : 2 * verify], np.int16).astype("f") / 32768
                )
                if anchor(prefix, 0, 1) != resume["anchor"]:
                    raise _SeekFailed
                del data[: 2 * verify]
                verify = 0
            if remaining:
                if len(data) < 2 * remaining:
                    continue
                yield (
                    start / RATE,
                    samples(remaining),
                    duration,
                )
                start += remaining
                remaining = 0
            if len(data) >= seconds * RATE * 2:
                # Cut near a pause within the last five seconds.
                end = seconds * RATE
                tail = np.frombuffer(data, np.int16, 5 * RATE, 2 * (end - 5 * RATE)).astype("f")
                quiet = np.argmin(np.mean(tail.reshape(-1, 1600) ** 2, axis=1))
                cut = int(end - 5 * RATE + 1600 * quiet + 800)
                yield (
                    start / RATE,
                    samples(cut),
                    duration,
                )
                start += cut
        if verify or remaining:
            raise _SeekFailed
        if data:
            yield start / RATE, samples(len(data) // 2), duration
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
