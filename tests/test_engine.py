import wave
from threading import Event
from unittest.mock import Mock

import pytest

from src import models
from src import transcription as tr
from src.audio import RATE, windows
from src.core import Cancelled, Settings


def test_oom(monkeypatch):
    engine = tr.Engine()
    monkeypatch.setattr(tr, "windows", lambda *_: iter([(0, range(RATE), 1)]))
    engine.load = Mock()
    engine.release = Mock()
    engine._infer = Mock(
        side_effect=[
            RuntimeError("CUDA out of memory"),
            RuntimeError("CUBLAS_STATUS_ALLOC_FAILED"),
            ([], "ru"),
        ]
    )
    cfg = Settings(batch=8)
    assert engine.run("x", cfg, Mock(), Event())["batch"] == 2
    assert [c.args[0].batch for c in engine.load.call_args_list] == [8, 4, 2]
    assert cfg.batch == 8
    assert engine.release.call_count == 2


@pytest.mark.parametrize(
    "error,retry,batch",
    [("CUDA out of memory", False, 4), ("CUDA out of memory", True, 1), ("driver error", True, 8)],
)
def test_no_cpu_fallback(monkeypatch, error, retry, batch):
    engine = tr.Engine()
    monkeypatch.setattr(tr, "windows", lambda *_: iter([(0, range(RATE), 1)]))
    engine.load = Mock()
    engine._infer = Mock(side_effect=RuntimeError(error))
    with pytest.raises(RuntimeError, match=error):
        engine.run("x", Settings(batch=batch), Mock(), Event(), retry=retry)
    engine.load.assert_called_once()


def test_stream(tmp_path):
    path = tmp_path / "запись.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, RATE, 0, "NONE", ""))
        wav.writeframes(b"\0\0" * RATE * 25)
    chunks = list(windows(path, Event(), seconds=10))
    assert len(chunks) > 1
    assert sum(len(samples) for _, samples, _ in chunks) == RATE * 25
    assert chunks[-1][0] + len(chunks[-1][1]) / RATE == 25
    event = Event()
    event.set()
    with pytest.raises(Cancelled):
        list(windows(path, event))
    with pytest.raises(Cancelled):
        tr.Engine().run(str(path), Settings(), Mock(), event)


def test_model_resume(monkeypatch, tmp_path):
    import hashlib

    import requests

    monkeypatch.setattr(models, "model_root", lambda: tmp_path)
    monkeypatch.setitem(
        models.INDEX,
        "small",
        dict(repo="local", revision="test", files={"x": [4, hashlib.sha256(b"abcd").hexdigest()]}),
    )
    path = models.folder("small")
    path.mkdir(parents=True)
    (path / "x.part").write_bytes(b"ab")
    response = Mock(status_code=206, headers={"Content-Range": "bytes 2-3/4"})
    response.iter_content.return_value = [b"cd"]
    request = Mock(
        return_value=Mock(__enter__=Mock(return_value=response), __exit__=Mock(return_value=False))
    )
    monkeypatch.setattr(requests, "get", request)
    models.download("small", Mock(), Event())
    models.download("small", Mock(), Event())
    assert request.call_count == 1 and request.call_args.kwargs["headers"] == {"Range": "bytes=2-"}
    assert (path / "x").read_bytes() == b"abcd"


@pytest.mark.parametrize("ext", ["wav", "flac"])
@pytest.mark.parametrize("channels,sr", [(1, 22050), (2, 48000)])
def test_resume_exact_samples(tmp_path, ext, channels, sr):
    import av
    import numpy as np

    from src.audio import anchor

    path = tmp_path / ("seek." + ext)
    data = np.random.default_rng(9).integers(-16000, 16000, (1, 37 * sr * channels), dtype=np.int16)
    with av.open(str(path), "w") as output:
        stream = output.add_stream("pcm_s16le" if ext == "wav" else "flac", rate=sr)
        layout = "mono" if channels == 1 else "stereo"
        stream.codec_context.layout = layout
        frame = av.AudioFrame.from_ndarray(data, format="s16", layout=layout)
        frame.sample_rate = sr
        for packet in stream.encode(frame) + stream.encode():
            output.mux(packet)
    full = list(windows(path, Event(), seconds=12))
    audio = np.concatenate([chunk for _, chunk, _ in full])
    for timestamp in (full[2][0], full[2][0] + 2.375):
        position = round(timestamp * RATE)
        end = full[2][0] + len(full[2][1]) / RATE
        marker = anchor(audio, 0, timestamp)
        result = list(
            windows(
                path, Event(), seconds=12, resume=dict(duration=timestamp, anchor=marker, window_end=end)
            )
        )
        assert result[0][0] == timestamp
        assert len(result[0][1]) == round(end * RATE) - position
        assert np.array_equal(np.concatenate([chunk for _, chunk, _ in result]), audio[position:])
    fallback = list(windows(path, Event(), seconds=12, resume=dict(duration=timestamp, anchor="bad")))
    assert fallback[0][0] == 0
    assert np.array_equal(np.concatenate([chunk for _, chunk, _ in fallback]), audio)


def test_hotwords(monkeypatch):
    from types import SimpleNamespace

    import faster_whisper

    pipeline = Mock()
    pipeline.transcribe.return_value = ([], SimpleNamespace(language="ru"))
    monkeypatch.setattr(faster_whisper, "BatchedInferencePipeline", lambda **kw: pipeline)
    for hints in ("", "Иван Петров, LocalWhisper"):
        tr.Engine()._infer(range(RATE), 0, Settings(hotwords=hints), "ru", Mock(), Event())
        assert pipeline.transcribe.call_args.kwargs["hotwords"] == (hints or None)


def test_cpu_does_not_run_gpu_calibration(monkeypatch):
    engine = tr.Engine()
    monkeypatch.setattr(tr, "windows", lambda *_: iter([(0, range(90 * RATE), 90)]))
    engine.load = Mock()
    engine.tune = Mock()
    engine._infer = Mock(return_value=([], "ru"))
    phases = []
    engine.run(
        "x", Settings(device="cpu", compute="int8", calibrate=True), Mock(), Event(), phase=phases.append
    )
    engine.tune.assert_not_called()
    engine._infer.assert_called_once()
    assert phases[0] == "Подготовка аудио" and phases[-1] == "Распознавание речи"
