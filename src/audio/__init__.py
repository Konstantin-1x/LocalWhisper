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
