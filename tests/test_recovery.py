import json
from threading import Event
from unittest.mock import Mock

import numpy as np
import pytest

from src import core, diarization, transcription
from src.audio import RATE
from src.core import Settings
from src.storage import History
from src.ui.worker import Worker


def test_partial_resume_and_diarization(tmp_path, monkeypatch):
    path = tmp_path / "media.wav"
    path.touch()
    monkeypatch.setattr(core, "DATA", tmp_path)
    (tmp_path / "cache").mkdir()
    history = History(tmp_path / "db")
    worker = Worker(history)
    worker.last = 0
    worker.engine = transcription.Engine()
    worker.engine.load = Mock()

    def infer(audio, offset, *args):
        return [{"start": offset, "end": offset + 1, "text": str(offset)}], "ru"

    worker.engine._infer = Mock(side_effect=infer)
    audio = np.zeros(RATE, dtype=np.float32)

    def broken(*_):
        yield 0, audio, 2
        raise RuntimeError("interrupted")

    monkeypatch.setattr(transcription, "windows", broken)
    destination = tmp_path / "export"
    destination.mkdir()
    (destination / "media.txt").write_text("keep")
    args = (str(path), Settings(diarize=True, speaker_count=3), str(destination), "TXT · Чистый текст")
    with pytest.raises(RuntimeError, match="interrupted"):
        worker.process("transcribe", args)
    (row,) = history.list()
    assert row["state"] == "partial"
    key = row["id"]
    history = History(tmp_path / "db")
    restarted = Worker(history)
    restarted.last = 0
    restarted.engine = worker.engine
    worker = restarted
    args = (str(path), Settings(**history.get(key)["settings"]), "", "")
    assert history.get(key)["result"]["duration"] == 1
    monkeypatch.setattr(transcription, "windows", lambda *_: iter([(0, audio, 2), (1, audio, 2)]))

    def fail(*args, prepared, speaker_count):
        from pathlib import Path

        assert speaker_count == 3
        assert Path(prepared).stat().st_size == 2 * RATE * 4
        raise RuntimeError("speaker failure")

    monkeypatch.setattr(diarization, "assign", fail)
    with pytest.raises(RuntimeError, match="speaker failure"):
        worker.process("transcribe", (*args, key))
    assert len(history.get(key)["result"]["segments"]) == 2 and history.incomplete(key)
    stamp = path.stat().st_mtime_ns
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="изменилась"):
        worker.process("transcribe", (*args, key))
    import os

    # Restore the original input identity for a final retry using the same database.
    path.write_bytes(b"")
    os.utime(path, ns=(stamp, stamp))
    monkeypatch.setattr(diarization, "assign", Mock())
    worker.process("transcribe", (*args, key))
    assert worker.engine.load.call_count == 2
    assert worker.engine._infer.call_count == 2
    assert not history.incomplete(key)
    assert (destination / "media.txt").read_text() == "keep"
    assert (destination / "media (2).txt").read_text("utf-8-sig").split() == ["0", "1"]
    assert len(history.list()) == 1
    assert len(history.get(key)["result"]["segments"]) == 2
    from src.ui.editor_waveform import peaks

    assert len(peaks(path, 2, Event())) == 100


def test_legacy_database_paging_edits_backup(tmp_path):
    h = History(tmp_path / "db")
    rows = [{"text": "1"}, {"text": "2"}]
    with h._connection() as db:
        db.execute(
            "INSERT INTO jobs(path,model,settings,result) VALUES (?,?,?,?)",
            ("p", "tiny", "{}", json.dumps({"segments": rows, "duration": 5})),
        )
    assert h.get(1)["result"]["segments"] == rows
    h.update(1, [{"text": "new"}, rows[1]], [0])
    h.update(1, [{"text": "ignored"}, {"text": "last"}], [1])
    assert h.get(1)["result"]["segments"] == [{"text": "new"}, {"text": "last"}]
    for i in range(15):
        h.save(str(i), {"model": "tiny"}, {"segments": []})
    assert len(h.list(limit=12)) == 12
    assert h.list(limit=1, offset=15)[0]["id"] == 1
    copy = tmp_path / "manual.sqlite3"
    h.backup(copy)
    h.delete(1)
    assert History(copy).get(1)["result"]["duration"] == 5
    with h._connection() as db:
        assert not db.execute("SELECT * FROM segments WHERE job=1").fetchall()


def test_batch_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "SETTINGS_DIR", tmp_path)
    engine = transcription.Engine()
    engine._infer = Mock(return_value=([{"text": "speech"}], "ru"))
    audio = range(31 * RATE)
    choice = engine.tune(audio, Settings(), Event())
    assert choice.batch in (4, 8, 16)
    assert engine.tune(audio, Settings(), Event()) == choice
    assert engine._infer.call_count == 4
    assert [call.args[2].batch for call in engine._infer.call_args_list] == [1, 4, 8, 16]
    assert all(call.kwargs["calibration"] for call in engine._infer.call_args_list[1:])


def test_calibration_cache_disk_full_does_not_abort_recognition(tmp_path, monkeypatch):
    import errno
    from pathlib import Path

    monkeypatch.setattr(core, "SETTINGS_DIR", tmp_path)
    engine = transcription.Engine()
    engine._infer = Mock(return_value=([{"text": "speech"}], "ru"))
    write = Mock(side_effect=OSError(errno.ENOSPC, "disk full"))
    monkeypatch.setattr(Path, "write_text", write)
    choice = engine.tune(range(31 * RATE), Settings(), Event())
    assert choice.batch in (4, 8, 16)
    write.assert_called_once()


def test_calibration_sends_sixteen_explicit_clips(monkeypatch):
    from types import SimpleNamespace

    import faster_whisper

    pipeline = Mock()
    pipeline.transcribe.return_value = ([], SimpleNamespace(language="ru"))
    monkeypatch.setattr(faster_whisper, "BatchedInferencePipeline", lambda **kwargs: pipeline)
    engine = transcription.Engine()
    engine._infer(range(90 * RATE), 0, Settings(batch=16), "ru", Mock(), Event(), calibration=True)
    options = pipeline.transcribe.call_args.kwargs
    clips = options["clip_timestamps"]
    assert len(clips) == options["batch_size"] == 16
    assert clips[0]["start"] == 0 and clips[-1]["end"] == 90
    assert all(a["end"] == b["start"] for a, b in zip(clips, clips[1:]))


def test_transcription_and_restart_do_not_create_backups(tmp_path, monkeypatch):
    from src import storage

    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setenv("LOCALWHISPER_HOME", str(tmp_path))
    worker = Worker(History())
    path = tmp_path / "sample.wav"
    path.touch()
    worker.engine = Mock()
    worker.engine.run.return_value = dict(segments=[{"text": "done"}], batch=8, duration=1)
    key, *_ = worker.process("transcribe", (str(path), Settings(), "", ""))
    assert History().get(key)["result"]["segments"][0]["text"] == "done"
    assert not (tmp_path / "database" / "backups").exists()


def test_release_comparison_rejects_changed_setup(tmp_path):
    from scripts.reproduce import ARTIFACTS, compare

    first, second = tmp_path / "a", tmp_path / "b"
    for folder in (first, second):
        folder.mkdir()
        for name in ARTIFACTS:
            (folder / name).write_bytes(b"stable")
    compare(first, second)
    (second / "LocalWhisper-Online-Setup-x64.exe").write_bytes(b"changed")
    with pytest.raises(RuntimeError, match="Online-Setup"):
        compare(first, second)


def test_save_inside_window_and_resume(tmp_path, monkeypatch):
    path = tmp_path / "speech.wav"
    path.touch()
    monkeypatch.setattr(core, "DATA", tmp_path)
    (tmp_path / "cache").mkdir()
    clock = [0]
    monkeypatch.setattr(transcription, "monotonic", lambda: clock[0], raising=False)
    audio = np.zeros(6 * RATE, dtype=np.float32)
    monkeypatch.setattr(transcription, "windows", lambda *_: iter([(0, audio, 6)]))
    history = History(tmp_path / "db")
    worker = Worker(history)
    worker.last = 0
    engine = worker.engine = transcription.Engine()
    engine.load = Mock()
    engine.release = Mock()
    args = (str(path), Settings(diarize=True), "", "")

    def interrupted(audio, offset, settings, language, tick, cancel, partial):
        clock[0] += 46
        partial(dict(start=0, end=2, text="first"))
        raise RuntimeError("crash")

    engine._infer = interrupted
    with pytest.raises(RuntimeError, match="crash"):
        worker.process("transcribe", args)
    (row,) = history.list()
    key = row["id"]
    saved = history.get(key)["result"]
    assert saved["duration"] == 2 and len(saved["segments"]) == 1
    saved["segments"][0]["text"] = "edited"
    history.update(key, saved["segments"])

    def retry(audio, offset, settings, language, tick, cancel, partial):
        assert len(audio) == (6 - offset) * RATE
        if offset == 2:
            clock[0] += 46
            partial(dict(start=2, end=4, text="second"))
            raise RuntimeError("CUDA out of memory")
        assert offset == 4
        return [dict(start=4, end=6, text="last")], "ru"

    engine._infer = retry

    def speakers(*args, prepared, speaker_count):
        from pathlib import Path

        assert speaker_count == 0
        assert Path(prepared).stat().st_size == 6 * RATE * 4

    monkeypatch.setattr(diarization, "assign", speakers)
    worker.process("transcribe", (*args, key))
    result = history.get(key)["result"]
    assert [s["text"] for s in result["segments"]] == ["edited", "second", "last"]
    assert not history.incomplete(key)


def test_cancel_before_first_timer(tmp_path, monkeypatch):
    from src.core import Cancelled

    path = tmp_path / "cancel.wav"
    path.touch()
    audio = np.zeros(3 * RATE, dtype=np.float32)
    monkeypatch.setattr(transcription, "windows", lambda *_: iter([(0, audio, 3)]))
    history = History(tmp_path / "db")
    worker = Worker(history)
    worker.last = 0
    engine = worker.engine = transcription.Engine()
    engine.load = Mock()

    def stop(audio, offset, settings, language, tick, cancel, partial):
        partial(dict(start=0, end=1, text="saved"))
        cancel.set()
        raise Cancelled()

    engine._infer = stop
    with pytest.raises(Cancelled):
        worker.process("transcribe", (str(path), Settings(), "", ""))
    (row,) = history.list()
    assert history.incomplete(row["id"])
    assert history.get(row["id"])["result"]["segments"][0]["text"] == "saved"


@pytest.mark.parametrize("failure", [MemoryError(), RuntimeError("CUDA out of memory")])
def test_memory_exhaustion_before_first_timer(tmp_path, monkeypatch, failure):
    path = tmp_path / "memory.wav"
    path.touch()
    audio = np.zeros(3 * RATE, dtype=np.float32)
    monkeypatch.setattr(transcription, "windows", lambda *_: iter([(0, audio, 3)]))
    worker = Worker(History(tmp_path / "db"))
    worker.last = 0
    worker.engine = transcription.Engine()
    worker.engine.load = Mock()

    def stop(audio, offset, settings, language, tick, cancel, partial):
        partial(dict(start=0, end=1, text="saved"))
        raise failure

    worker.engine._infer = stop
    with pytest.raises(type(failure)):
        worker.process("transcribe", (str(path), Settings(batch=1), "", ""))
    reopened = History(tmp_path / "db")
    (row,) = reopened.list()
    assert row["state"] == "partial"
    assert reopened.get(row["id"])["result"]["segments"][0]["text"] == "saved"


def test_sqlite_full_rolls_back_draft(tmp_path, monkeypatch):
    import sqlite3
    from contextlib import contextmanager

    from src.ui.worker import resource_error

    history = History(tmp_path / "db")
    settings = {"model": "tiny"}
    draft = {"duration": 1, "segments": [{"text": "original"}]}
    key = history.save("input.wav", settings, draft, state="partial")
    connect = history._connection

    @contextmanager
    def limited():
        with connect() as db:
            pages = db.execute("PRAGMA page_count").fetchone()[0]
            db.execute(f"PRAGMA max_page_count={pages}")
            yield db

    monkeypatch.setattr(history, "_connection", limited)
    with pytest.raises(sqlite3.OperationalError) as error:
        history.save(
            "input.wav", settings, {"duration": 2, "segments": [{"text": "a" * 500000}]}, key=key
        )
    assert error.value.sqlite_errorcode == sqlite3.SQLITE_FULL
    assert "места на диске" in resource_error(error.value, "cpu")
    reopened = History(tmp_path / "db")
    assert reopened.incomplete(key)
    assert reopened.get(key)["result"] == draft
    with reopened._connection() as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_disk_full_during_export_preserves_history(tmp_path, monkeypatch):
    import errno

    from src.ui import worker as jobs

    path = tmp_path / "sample.wav"
    path.touch()
    worker = Worker(History(tmp_path / "db"))
    worker.engine = Mock()
    result = dict(segments=[{"text": "finished"}], batch=1, duration=5)
    worker.engine.run.return_value = result
    monkeypatch.setattr(jobs, "export", Mock(side_effect=OSError(errno.ENOSPC, "disk full")))
    key, _, _, target, warning = worker.process(
        "transcribe", (str(path), Settings(), str(tmp_path), "TXT · Чистый текст")
    )
    assert not target and "сохранён в истории" in warning and "Освободите место" in warning
    assert not path.with_suffix(".txt").exists()
    assert worker.history.get(key)["result"] == result


@pytest.mark.parametrize("end", [1, 3])
def test_retry_after_vram_error_keeps_new_phrases_once(tmp_path, monkeypatch, end):
    audio = np.zeros(3 * RATE, dtype=np.float32)
    monkeypatch.setattr(transcription, "windows", lambda *_: iter([(0, audio, 3)]))
    monkeypatch.setattr(core, "DATA", tmp_path)
    (tmp_path / "cache").mkdir()
    path = tmp_path / "speech.wav"
    path.touch()
    engine = transcription.Engine()
    engine.load = Mock()
    saved = []

    def infer(audio, offset, settings, language, tick, cancel, partial):
        if settings.batch == 8:
            partial(dict(start=0, end=end, text="first"))
            raise RuntimeError("CUDA out of memory")
        assert settings.batch == 4 and offset == 1 and len(audio) == 2 * RATE
        return [dict(start=1, end=3, text="second")], "ru"

    engine._infer = infer
    result = engine.run(path, Settings(batch=8), Mock(), Event(), checkpoint=saved.append)
    assert saved[0]["duration"] == end
    assert [s["text"] for s in result["segments"]] == (["first"] if end == 3 else ["first", "second"])


@pytest.mark.parametrize("verified", [True, False])
def test_resume_seek_and_waveform(tmp_path, monkeypatch, verified):
    import wave

    from src.audio import anchor, fingerprint, windows

    path = tmp_path / "record.wav"
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", ""))
        out.writeframes(np.arange(12 * RATE, dtype=np.int16).tobytes())
    monkeypatch.setattr(core, "DATA", tmp_path)
    (tmp_path / "cache").mkdir()
    _, samples, _ = next(windows(path, Event()))
    engine = transcription.Engine()
    engine.load = Mock()
    engine._infer = Mock(return_value=([{"text": "new"}], "ru"))
    marker = anchor(samples, 0, 8) if verified else "corrupt"
    snapshot = dict(segments=[{"text": "old"}], duration=8, window_end=12, anchor=marker)
    final = engine.run(path, Settings(), Mock(), Event(), checkpoint=Mock(), resume=snapshot)
    assert [s["text"] for s in final["segments"]] == ["old", "new"]
    chunk, offset = engine._infer.call_args.args[:2]
    assert offset == 8 and np.array_equal(chunk, samples[8 * RATE :])
    cache = tmp_path / "cache" / f"wave-{fingerprint(path)}.f32"
    # Never publish the waveform for a partial suffix as the full waveform.
    assert cache.exists() is not verified


def test_history_search_and_title(tmp_path):
    db = History(tmp_path / "db")
    key = db.save(
        "Июнь.wav",
        {"model": "tiny"},
        {"duration": 42, "segments": [{"text": "Итоги"}, {"text": "Совещание 100%"}]},
    )
    db.rename(key, "Звонок")
    for term in ("звонок", "ИЮНЬ", "совещАНИЕ", "100%"):
        (row,) = db.list(query=term)
        assert row["title"] == "Звонок" and row["preview"] == "Итоги" and row["duration"] == 42
    assert db.get(key)["path"] == "Июнь.wav"
    db.update(key, [{"text": "Другой текст"}])
    assert not db.list(query="совещание")
    assert db.list(query="другой")
