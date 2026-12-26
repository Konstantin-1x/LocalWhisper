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
    args = (str(path), Settings(diarize=True), "", "")
    with pytest.raises(RuntimeError, match="interrupted"):
        worker.process("transcribe", args)
    (row,) = history.list()
    assert row["state"] == "partial"
    key = row["id"]
    assert history.get(key)["result"]["duration"] == 1
    monkeypatch.setattr(transcription, "windows", lambda *_: iter([(0, audio, 2), (1, audio, 2)]))

    def fail(*args, prepared):
        from pathlib import Path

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
    assert worker.engine._infer.call_count == 2
    assert not history.incomplete(key)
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
    h.daily_backup()
    h.daily_backup()
    (copy,) = (tmp_path / "backups").glob("*.sqlite3")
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
    assert engine._infer.call_count == 3
