import hashlib
from threading import Event
from zipfile import ZipFile

import pytest

from src.core import Cancelled
from src.gpu import installer


def test_install_verified_only(tmp_path, monkeypatch):
    target = tmp_path / "nvidia"
    archive = tmp_path / "cuda.zip"
    with ZipFile(archive, "w") as z:
        z.writestr("_internal/nvidia/test/bin/runtime.dll", b"test")
    monkeypatch.setattr(installer, "SIZE", archive.stat().st_size)
    cancel = Event()

    def install():
        installer.install(tmp_path, lambda *args: None, cancel)

    with pytest.raises(ValueError):
        install()
    assert not target.exists()
    with ZipFile(archive, "w") as z:
        z.writestr("_internal/nvidia/test/bin/runtime.dll", b"test")
    monkeypatch.setattr(installer, "SHA", hashlib.sha256(archive.read_bytes()).hexdigest())
    cancel.set()
    with pytest.raises(Cancelled):
        install()
    assert not target.exists()
    cancel.clear()
    install()
    assert (target / "test/bin/runtime.dll").read_bytes() == b"test"
    assert not archive.exists()
    other = target / "keep.txt"
    other.write_bytes(b"keep")
    (target / "test/bin/runtime.dll").write_bytes(b"bad!")
    with ZipFile(archive, "w") as z:
        z.writestr("_internal/nvidia/test/bin/runtime.dll", b"test")
    monkeypatch.setattr(installer, "SHA", hashlib.sha256(archive.read_bytes()).hexdigest())
    install()
    assert (target / "test/bin/runtime.dll").read_bytes() == b"test"
    assert other.read_bytes() == b"keep"


def test_resume_cuda_download(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    import requests

    archive = tmp_path / "cuda.zip"
    with ZipFile(archive, "w") as z:
        z.writestr("_internal/nvidia/test/bin/runtime.dll", b"test")
    raw = archive.read_bytes()
    archive.unlink()
    size = len(raw)
    monkeypatch.setattr(installer, "SIZE", size)
    monkeypatch.setattr(installer, "SHA", hashlib.sha256(raw).hexdigest())
    monkeypatch.setattr(installer, "UNPACKED", 4)
    response = MagicMock()
    response.__enter__.return_value = response
    response.status_code = 200
    response.iter_content.return_value = [raw[:10]]
    request = MagicMock(return_value=response)
    monkeypatch.setattr(requests, "get", request)
    with pytest.raises(OSError):
        installer.install(tmp_path, MagicMock(), Event())
    assert not (tmp_path / "nvidia").exists()
    response.status_code = 206
    response.headers = {"Content-Range": f"bytes 10-{size - 1}/{size}"}
    response.iter_content.return_value = [raw[10:]]
    installer.install(tmp_path, MagicMock(), Event())
    assert request.call_args.kwargs["headers"] == {"Range": "bytes=10-"}
    assert (tmp_path / "nvidia/test/bin/runtime.dll").read_bytes() == b"test"


def test_locked_cuda_retry(tmp_path, monkeypatch):
    from pathlib import Path

    archive = tmp_path / "cuda.zip"
    dll = tmp_path / "nvidia/test/bin/damaged.dll"
    dll.parent.mkdir(parents=True)
    dll.write_bytes(b"bad")
    good = dll.with_name("good.dll")
    good.write_bytes(b"keep")
    timestamp = good.stat().st_mtime_ns
    with ZipFile(archive, "w") as z:
        z.writestr("_internal/nvidia/test/bin/damaged.dll", b"new")
        z.writestr("_internal/nvidia/test/bin/good.dll", b"keep")
        z.writestr("_internal/nvidia/test/bin/missing.dll", b"added")
    monkeypatch.setattr(installer, "SIZE", archive.stat().st_size)
    monkeypatch.setattr(installer, "UNPACKED", 12)
    monkeypatch.setattr(installer, "SHA", hashlib.sha256(archive.read_bytes()).hexdigest())
    with monkeypatch.context() as patch:

        def locked(self, dest):
            assert dest == dll
            raise PermissionError

        patch.setattr(Path, "replace", locked)
        with pytest.raises(OSError, match="damaged.dll"):
            installer.install(tmp_path, lambda *_: None, Event())
    assert archive.exists() and dll.read_bytes() == b"bad"
    installer.install(tmp_path, lambda *_: None, Event())
    assert dll.read_bytes() == b"new"
    assert dll.with_name("missing.dll").read_bytes() == b"added"
    assert good.stat().st_mtime_ns == timestamp
