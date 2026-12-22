"""No network, weights or user settings required."""

import hashlib
import json
import os
from pathlib import Path
from threading import Event
from unittest.mock import MagicMock, Mock

import pytest
import requests

from src import models
from src.core import Cancelled
from src.models import catalog

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def response_for(spec):
    siblings = []
    for filename, (size, digest) in spec["files"].items():
        entry = {"rfilename": filename, "size": size}
        if len(digest) == 64:
            entry["lfs"] = {"size": size, "sha256": digest}
        else:
            entry["blobId"] = digest
        siblings.append(entry)
    return {
        "id": spec["repo"],
        "sha": spec["revision"],
        "cardData": {"license": "mit"},
        "siblings": siblings,
    }


@pytest.mark.parametrize("change", ["repo", "revision", "license", "digest", "size", "missing"])
def test_invalid_metadata(change):
    data = response_for(models.INDEX["tiny"])
    blob = next(item for item in data["siblings"] if item["rfilename"] == "model.bin")
    if change == "repo":
        data["id"] = "other/model"
    elif change == "revision":
        data["sha"] = "../../main"
    elif change == "license":
        data["cardData"]["license"] = "other"
    elif change == "digest":
        blob["lfs"]["sha256"] = "f" * 40
    elif change == "size":
        blob["size"] = blob["lfs"]["size"] = 0
    else:
        data["siblings"].pop()
    with pytest.raises(ValueError):
        catalog.parse("tiny", data)


def test_refresh_cache_and_error(tmp_path, monkeypatch):
    monkeypatch.setattr(catalog, "CACHE", tmp_path / "catalog.json")
    monkeypatch.setattr(catalog, "INDEX", catalog.BUNDLED.copy())
    session = MagicMock()
    session.__enter__.return_value = session
    monkeypatch.setattr(requests, "Session", lambda: session)
    payloads = []
    for spec in catalog.BUNDLED.values():
        response = MagicMock(status_code=200)
        response.__enter__.return_value = response
        response.iter_content.return_value = [json.dumps(response_for(spec)).encode()]
        payloads.append(response)
    for _ in catalog.PUBLISHERS:
        response = MagicMock(status_code=200)
        response.__enter__.return_value = response
        response.iter_content.return_value = [b"[]"]
        payloads.append(response)
    session.get.side_effect = payloads
    assert catalog.cached() == ({}, 0)
    result = catalog.refresh(Event())
    assert catalog.cached() == result
    assert result[0] == catalog.BUNDLED
    assert session.get.call_count == len(payloads)
    assert not session.trust_env
    for call, spec in zip(
        session.get.call_args_list[: len(catalog.BUNDLED)], catalog.BUNDLED.values(), strict=True
    ):
        assert call.args[0] == f"https://huggingface.co/api/models/{spec['repo']}?blobs=true"
        assert not call.kwargs["allow_redirects"]
    session.get.side_effect = requests.ConnectionError()
    with pytest.raises(requests.ConnectionError):
        catalog.refresh(Event())
    assert catalog.cached() == result
    catalog.CACHE.write_text("{}")
    assert catalog.cached() == ({}, 0)


def test_new_model_offline_baseline(tmp_path, monkeypatch):
    monkeypatch.setattr(catalog, "CACHE", tmp_path / "catalog.json")
    monkeypatch.setattr(catalog, "DISCOVERED", tmp_path / "discovered.json")
    monkeypatch.setattr(catalog, "INDEX", catalog.BUNDLED.copy())
    new = {**catalog.BUNDLED["tiny"], "repo": "Systran/faster-whisper-large-v9"}
    entry = {
        "id": new["repo"],
        "library_name": "ctranslate2",
        "pipeline_tag": "automatic-speech-recognition",
        "tags": ["ru", "en", "license:mit"],
    }
    listing = [
        {**entry, "id": "other/faster-whisper-invalid"},
        {**entry, "id": "Systran/faster-whisper-../../unsafe"},
        {**entry, "id": "Systran/faster-whisper-speaker"},
        {**entry, "tags": ["en"]},
        entry,
    ]

    def get(session, path, cancel):
        if path.startswith("?"):
            return listing
        for spec in [*catalog.BUNDLED.values(), new]:
            if path == f"/{spec['repo']}?blobs=true":
                return response_for(spec)
        pytest.fail(path)

    monkeypatch.setattr(catalog, "_get", get)
    first, _ = catalog.refresh(Event())
    assert first == catalog.BUNDLED | {"large-v9": new}
    new["revision"] = "1" * 40
    latest = catalog.refresh(Event())
    assert latest[0]["large-v9"] == new
    catalog.INDEX.pop("large-v9")
    catalog._restore()
    assert catalog.INDEX == first
    assert catalog.cached() == latest
    listing.clear()
    assert catalog.refresh(Event())[0] == latest[0]
    unsafe = {**new, "files": {**new["files"], "../evil": [99, "a" * 40]}}
    catalog.write_json(catalog.DISCOVERED, {"large-v9": unsafe})
    catalog.INDEX.pop("large-v9")
    catalog._restore()
    assert catalog.INDEX == catalog.BUNDLED


def test_update_cancel_rollback_remove(tmp_path, monkeypatch):
    def manifest(revision, content):
        return {
            **models.INDEX["tiny"],
            "revision": revision * 40,
            "files": {"model.bin": [len(content), hashlib.sha256(content).hexdigest()]},
        }

    base = manifest("a", b"old")
    target = manifest("b", b"new data")
    monkeypatch.setitem(models.INDEX, "tiny", base)
    monkeypatch.setattr(models, "model_root", lambda: tmp_path)
    root = models.folder("tiny")
    root.mkdir()
    (root / "model.bin").write_bytes(b"old")
    user = root / "family.wav"
    user.write_bytes(b"personal")
    cancel = Event()
    fetch = Mock(side_effect=lambda spec, filename, path, *_: path.write_bytes(b"new data"))
    monkeypatch.setattr(models, "_fetch", fetch)
    with pytest.raises(Cancelled):
        models.download("tiny", lambda *_: cancel.set(), cancel, target=target)
    assert models.folder("tiny") == root
    assert models.installed("tiny")
    cancel.clear()
    models.download("tiny", Mock(), cancel, target=target)
    assert models.revisions("tiny") == (target, base)
    assert models.installed("tiny")
    assert (models.folder("tiny") / "model.bin").read_bytes() == b"new data"
    models.verify("tiny", Mock(), cancel)
    models.download("tiny", Mock(), cancel, rollback=True)
    assert models.revisions("tiny") == (base, target)
    assert models.folder("tiny") == root
    assert fetch.call_count == 1
    models.remove("tiny")
    assert list(root.iterdir()) == [user]


def test_opt_in_and_safe_shutdown(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

    from src.ui.models import ModelsPage

    app = QApplication.instance() or QApplication([])
    shell = QWidget()
    shell.prefs = QSettings(str(Path(tmp_path) / "options.ini"), QSettings.IniFormat)
    monkeypatch.setattr(catalog, "CACHE", tmp_path / "empty.json")
    monkeypatch.setattr(models, "model_root", lambda: tmp_path)
    check = Mock(side_effect=lambda event: event.wait(timeout=2))
    monkeypatch.setattr(catalog, "refresh", check)
    page = ModelsPage(shell)
    app.processEvents()
    assert not page.auto.isChecked()
    check.assert_not_called()
    page.latest["tiny"] = {**models.INDEX["tiny"], "revision": "a" * 40}
    page.grid.selectRow(page.names.index("tiny"))
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.No)
    page.get.click()
    assert not page.busy()
    page.auto.setChecked(True)
    job = page.check_job
    page.shutdown()
    assert not job.isRunning()
    check.assert_called_once()
    page.daily()
    check.assert_called_once()
    app.processEvents()
    shell.close()
