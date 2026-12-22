from threading import Event
from unittest.mock import Mock

import pytest
import requests

from src import core, models
from src.core import Cancelled


def test_model_locations_persist_and_are_independent(tmp_path, monkeypatch):
    from src.diarization import speaker_root

    monkeypatch.setattr(core, "SETTINGS_DIR", tmp_path)
    core.set_model_root(tmp_path / "default")
    models.set_location("tiny", tmp_path / "другой диск")
    models.set_location("speaker", tmp_path / "voices")
    root = tmp_path / "другой диск" / "tiny"
    root.mkdir()
    (root / "model.bin").write_bytes(b"abc")
    monkeypatch.setitem(models.INDEX, "tiny", dict(files={"model.bin": [3, "x"]}))
    core.set_model_root(tmp_path / "replacement")
    assert models.folder("tiny") == root
    assert models.installed("tiny")
    assert speaker_root() == tmp_path / "voices" / "speaker"
    assert models.folder("small") == tmp_path / "replacement" / "small"
    models.set_location("tiny", None)
    assert models.folder("tiny") == tmp_path / "replacement" / "tiny"
    assert (root / "model.bin").read_bytes() == b"abc"
    with pytest.raises(ValueError):
        models.set_location("../outside", tmp_path)


def test_recognizes_existing_files_and_removes_only_own_files(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "SETTINGS_DIR", tmp_path)
    core.set_model_root(tmp_path / "custom")
    monkeypatch.setitem(models.INDEX, "tiny", dict(files={"model.bin": [3, "x"]}))
    folder = models.folder("tiny")
    folder.mkdir()
    (folder / "model.bin").write_bytes(b"abc")
    personal = folder / "original.wav"
    personal.write_bytes(b"keep")
    assert models.installed("tiny")
    with pytest.raises(ValueError):
        models.verify("tiny", Mock(), Event())
    assert not models.installed("tiny")
    models.remove("tiny")
    assert personal.read_bytes() == b"keep"
    assert not (folder / "model.bin").exists()


def test_cancel_and_disconnected_download_do_not_install(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "model_root", lambda: tmp_path)
    fetch = Mock(side_effect=requests.ConnectionError("offline"))
    monkeypatch.setattr(requests, "get", fetch)
    event = Event()
    event.set()
    with pytest.raises(Cancelled):
        models.download("tiny", Mock(), event)
    fetch.assert_not_called()
    event.clear()
    with pytest.raises(requests.ConnectionError):
        models.download("tiny", Mock(), event)
    assert not models.installed("tiny")


def test_gpu_missing(monkeypatch):
    import ctranslate2

    from src.gpu import runtime

    monkeypatch.setattr(ctranslate2, "get_cuda_device_count", lambda: 0)
    state = runtime()
    assert not state["cuda"] and "NVIDIA" in state["error"]
