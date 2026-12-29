"""Loopback-only integration test for the Qt model transfer and HTTP Range retry."""

import hashlib
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QMessageBox

from src import models
from src.ui.models import install_selected


@pytest.mark.parametrize("component", ["vad", "speaker"])
def test_oversize_model_rejected_before_install(tmp_path, monkeypatch, component):
    import sys
    from threading import Event
    from unittest.mock import MagicMock

    from src import core, diarization

    response = MagicMock()
    response.__enter__.return_value = response
    response.status_code = 200
    response.iter_content.return_value = iter([b"x" * (256 * 1024)] * 30)
    monkeypatch.setattr("requests.get", lambda *args, **kwargs: response)
    monkeypatch.setattr(core, "model_root", lambda: tmp_path)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(diarization, "speaker_root", lambda: tmp_path)
    monkeypatch.setattr(diarization, "find_spec", lambda *_: True)
    with pytest.raises(ValueError, match="Превышен размер"):
        if component == "vad":
            core.ensure_vad(Event())
        else:
            diarization.download(lambda *_: None, Event())
    assert not list(tmp_path.rglob("*.onnx"))
    assert all(p.stat().st_size <= 1245151 for p in tmp_path.rglob("*.part"))


@pytest.mark.parametrize("mode", ["range", "restart", "corrupt"])
def test_interrupted_transfer(tmp_path, monkeypatch, mode):
    app = QApplication.instance() or QApplication([])
    data = bytes(range(256)) * 4096
    cut = len(data) // 2
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.headers.get("Range"))
            offset = cut if len(seen) > 1 and mode != "restart" else 0
            self.send_response(206 if offset else 200)
            self.send_header("Content-Length", str(len(data) - offset))
            if offset:
                self.send_header("Content-Range", f"bytes {offset}-{len(data) - 1}/{len(data)}")
            self.end_headers()
            if len(seen) == 1:
                self.wfile.write(data[:cut])
                self.close_connection = True
            elif mode == "corrupt":
                self.wfile.write(b"x" * (len(data) - offset))
            else:
                self.wfile.write(data[offset:])

    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr(models, "model_root", lambda: tmp_path)
    monkeypatch.setattr(models, "ensure_vad", lambda _: None)
    monkeypatch.setattr(models, "vad_ready", lambda: True)
    monkeypatch.setitem(
        models.INDEX,
        "tiny",
        dict(
            repo="fixture",
            revision="test",
            files={"model.bin": [len(data), hashlib.sha256(data).hexdigest()]},
        ),
    )
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: errors.append(args[-1]))
    target = models.folder("tiny") / "model.bin"
    part = target.with_name("model.bin.part")
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        original = models.fetch_file

        def local(url, *args):
            return original(f"http://127.0.0.1:{server.server_port}/model.bin", *args)

        monkeypatch.setattr(models, "fetch_file", local)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            assert install_selected(["tiny"], setup=False) == 1
            assert errors and not target.exists() and not models.installed("tiny")
            assert part.read_bytes() == data[:cut]
            result = install_selected(["tiny"], setup=False)
            assert seen == [None, f"bytes={cut}-"]
            assert not part.exists()
            if mode == "corrupt":
                assert result == 1 and not target.exists() and not models.installed("tiny")
            else:
                assert result == 0 and target.read_bytes() == data and models.installed("tiny")
        finally:
            server.shutdown()
            thread.join()
            models._invalid.discard(target.parent)
            app.processEvents()
