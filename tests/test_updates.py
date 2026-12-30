from threading import Event
from zipfile import ZipFile

import pytest

from src import updates as u


def release(version):
    return {
        "tag_name": "v" + version,
        "prerelease": "-" in version,
        "body": "Тест",
        "assets": [
            {"name": "app.zip", "size": 12, "digest": "sha256:" + "a" * 64},
            {"name": "cuda.zip", "digest": "sha256:" + u.CUDA_SHA},
        ],
    }


def test_release_channels():
    releases = [release("1.0.0-rc.10"), release("1.0.0-rc.9"), release("0.9.0")]
    assert u.choose(releases, "1.0.0-rc.9").version == "1.0.0-rc.10"
    assert u.choose(releases, "0.8.0").version == "0.9.0"
    assert u.choose(releases, "0.9.0") is None
    releases[0]["assets"][0]["digest"] = None
    with pytest.raises(ValueError):
        u.choose(releases, "1.0.0-rc.9")


def test_first_stable_upgrade():
    releases = [release("1.0.0"), release("0.9.0-rc.11")]
    for previous in ("0.9.0-rc.9", "0.9.0-rc.10", "0.9.0-rc.11"):
        update = u.choose(releases, previous)
        assert update.version == "1.0.0" and update.compatible
    assert u.choose([release("2.0.0-rc.1"), *releases], "1.0.0") is None


def test_extract(tmp_path):
    archive = tmp_path / "app.zip"
    with ZipFile(archive, "w") as z:
        z.writestr("LocalWhisper.exe", b"test")
        z.writestr("_internal/../evil", b"x")
    with pytest.raises(ValueError):
        u.unpack(archive, tmp_path / "stage", Event())
    assert not (tmp_path / "evil").exists()


@pytest.mark.parametrize("broken", [True, False])
def test_switch_preserves_data(tmp_path, broken):
    stage = tmp_path / "work" / "new"
    for folder, version in ((tmp_path, "old"), (stage, "new")):
        (folder / "_internal").mkdir(parents=True)
        (folder / u.EXE).write_text(version)
        (folder / "_internal/lib").write_text(version)
    cuda = tmp_path / "_internal/nvidia"
    cuda.mkdir()
    (cuda / "test.dll").write_text("keep")
    (tmp_path / "history").write_text("safe")

    def verify():
        assert (tmp_path / u.EXE).read_text() == "new"
        if broken:
            raise RuntimeError("failed")

    if broken:
        with pytest.raises(RuntimeError):
            u.switch(tmp_path, stage, verify)
    else:
        u.switch(tmp_path, stage, verify)
    expected = "old" if broken else "new"
    assert (tmp_path / u.EXE).read_text() == expected
    assert (tmp_path / "_internal/lib").read_text() == expected
    assert (cuda / "test.dll").read_text() == "keep"
    assert (tmp_path / "history").read_text() == "safe"


def test_bad_download(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    import requests

    response = MagicMock()
    response.__enter__.return_value = response
    response.status_code = 200
    response.iter_content.return_value = [b"x" * 12]
    monkeypatch.setattr(requests, "get", MagicMock(return_value=response))
    with pytest.raises(ValueError):
        u.download(u.choose([release("1.0.0")], "0.9.0"), tmp_path, lambda *_: None, Event())
    assert not (tmp_path / "app.zip").exists()


def test_interrupted_download_leaves_installation_intact(tmp_path, monkeypatch):
    import sys
    from unittest.mock import MagicMock

    import requests

    exe = tmp_path / u.EXE
    exe.write_bytes(b"old")
    monkeypatch.setattr(u, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    response = MagicMock()
    response.__enter__.return_value = response
    response.status_code = 200
    response.iter_content.return_value = [b"x"]
    monkeypatch.setattr(requests, "get", MagicMock(return_value=response))
    with pytest.raises(OSError, match="прервалась"):
        u.prepare(u.choose([release("1.0.0")], "0.9.0"), lambda *_: None, Event())
    assert list(tmp_path.iterdir()) == [exe] and exe.read_bytes() == b"old"
