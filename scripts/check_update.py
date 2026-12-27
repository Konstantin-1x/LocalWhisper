"""Offline Windows smoke test for the packaged update runner and rollback."""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from threading import Event
from unittest.mock import patch
from zipfile import ZipFile

import requests

from src import updates
from src.core import VERSION
from src.storage import History


def main():
    bundle = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(dir="build") as temp:
        base = Path(temp).resolve()
        root = base / "LocalWhisper"
        shutil.copytree(
            bundle / "_internal", root / "_internal", ignore=shutil.ignore_patterns("nvidia")
        )
        shutil.copy2(bundle / updates.EXE, root / updates.EXE)
        marker = root / "_internal/nvidia/test.dll"
        marker.parent.mkdir()
        marker.write_bytes(b"keep")
        with ZipFile(base / "app.zip", "w") as z:
            for path in root.rglob("*"):
                if path.is_file() and path != marker:
                    z.write(path, path.relative_to(root))
        archive = base / "app.zip"
        with archive.open("rb") as handle:
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        profile = base / "user"
        profile.mkdir()
        state = profile / "test.txt"
        state.write_text("keep")
        db = profile / "database/history.sqlite3"
        history = History(db)
        record = dict(duration=4, segments=[dict(start=0, end=4, text="Сохранённый текст")])
        key = history.save("test.wav", {"model": "tiny"}, record, state="partial")
        history.rename(key, "Черновик")
        settings = profile / "settings/ui.ini"
        settings.parent.mkdir()
        settings.write_text("[General]\ndevice=cpu\n", "utf8")
        saved_settings = settings.read_bytes()

        def local_package(url, **kwargs):
            assert url.startswith("https://github.com/Konstantin-1x/LocalWhisper/releases/download/")
            response = requests.Response()
            response.status_code = 200
            response.raw = archive.open("rb")
            return response

        for broken in (True, False):
            version = "0.0.0" if broken else VERSION
            release = updates.Release(version, "", archive.stat().st_size, digest, True)
            original = root / "_internal/previous-marker"
            original.touch()
            with (
                patch.object(updates, "ROOT", root),
                patch.object(sys, "frozen", True, create=True),
                patch.object(requests, "get", local_package),
            ):
                work = updates.prepare(release, lambda *_: None, Event())
            env = dict(
                os.environ,
                LOCALWHISPER_HOME=str(profile),
                QT_QPA_PLATFORM="offscreen",
                PYINSTALLER_RESET_ENVIRONMENT="1",
            )
            parent = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(1)"])
            result = subprocess.run(
                [work / "runner" / updates.EXE, "--apply-update", str(parent.pid), version],
                cwd=work,
                env=env,
                timeout=150,
            )
            parent.wait()
            assert result.returncode == int(broken), result.returncode
            deadline = time.monotonic() + 30
            while work.exists() and time.monotonic() < deadline:
                time.sleep(0.2)
            assert not work.exists(), work
            assert original.exists() == broken
            assert state.read_text() == "keep" and marker.read_bytes() == b"keep"
            assert settings.read_bytes() == saved_settings
            reopened = History(db)
            assert reopened.incomplete(key)
            assert reopened.get(key)["result"] == record
            assert reopened.get(key)["title"] == "Черновик"
            print("rollback" if broken else "upgrade", "OK", flush=True)
        time.sleep(1)


if __name__ == "__main__":
    main()
