"""Opt-in GitHub releases. Only replace the executable and its private runtime."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZipFile

from packaging.version import Version

from src.core import ROOT, VERSION, Cancelled
from src.gpu.installer import SHA as CUDA_SHA
from src.models import fetch_file

REPO = "Konstantin-1x/LocalWhisper"
EXE = "LocalWhisper.exe"


@dataclass(frozen=True)
class Release:
    version: str
    notes: str
    size: int
    digest: str
    compatible: bool


def choose(releases, current=VERSION):
    local = Version(current)
    candidates = []
    for item in releases:
        tag = item.get("tag_name", "")
        if item.get("draft") or not re.fullmatch(r"v[0-9]+[.][0-9]+[.][0-9]+(-rc[.][0-9]+)?", tag):
            continue
        version = Version(tag[1:])
        if not local.is_prerelease and (version.is_prerelease or item.get("prerelease")):
            continue
        if version > local:
            candidates.append((version, item))
    if not candidates:
        return None
    _, item = max(candidates, key=lambda pair: pair[0])
    assets = {a["name"]: a for a in item["assets"]}
    app = assets.get("app.zip", {})
    digest = app.get("digest") or ""
    if not re.fullmatch("sha256:[a-f0-9]{64}", digest) or not 0 < app.get("size", 0) < 2**31:
        raise ValueError("GitHub не подтвердил размер или SHA-256 пакета приложения.")
    compatible = assets.get("cuda.zip", {}).get("digest") == "sha256:" + CUDA_SHA
    return Release(
        item["tag_name"][1:], (item.get("body") or "")[:4000], app["size"], digest[7:], compatible
    )


def check():
    import requests

    with requests.get(
        f"https://api.github.com/repos/{REPO}/releases?per_page=100",
        timeout=(8, 20),
        allow_redirects=False,
    ) as response:
        if response.status_code != 200:
            raise OSError(f"GitHub недоступен (HTTP {response.status_code}). Повторите позже.")
        return choose(response.json())


def download(release, folder, progress, cancel):
    archive = folder / "app.zip"
    url = f"https://github.com/{REPO}/releases/download/v{release.version}/app.zip"
    fetch_file(url, archive, release.size, release.digest, 0, release.size, progress, cancel)
    return archive


def unpack(archive, stage, cancel):
    with ZipFile(archive) as z:
        size = sum(i.file_size for i in z.infolist())
        if size > 2**31 or shutil.disk_usage(stage.parent).free < size:
            raise OSError("Недостаточно места для распаковки обновления.")
        for info in z.infolist():
            name = info.filename
            parts = name.split("/")
            if (
                (name != EXE and not name.startswith("_internal/"))
                or any(
                    not p
                    or p in (".", "..")
                    or p.rstrip(". ") != p
                    or ":" in p
                    or chr(92) in p
                    or Path(p).is_reserved()
                    for p in parts
                )
                or (len(parts) > 1 and parts[1].lower() == "nvidia")
            ):
                raise ValueError("Недопустимая структура пакета обновления.")
            dest = stage / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, dest.open("xb") as out:
                while block := src.read(1024**2):
                    if cancel.is_set():
                        raise Cancelled()
                    out.write(block)
    if not (stage / EXE).is_file() or not (stage / "_internal").is_dir():
        raise ValueError("Неполный пакет обновления.")


def prepare(release, progress, cancel):
    if not getattr(sys, "frozen", False) or not release.compatible:
        raise RuntimeError("Для этой версии нужен Online Setup.")
    work = Path(tempfile.mkdtemp(dir=ROOT, prefix=".lw-update-"))
    try:
        archive = download(release, work, progress, cancel)
        unpack(archive, work / "new", cancel)
        archive.unlink()
        # Run the current updater outside both directories being exchanged.
        helper = work / "runner"
        helper.mkdir()
        shutil.copy2(ROOT / EXE, helper / EXE)

        def copy(src, dst):
            if cancel.is_set():
                raise Cancelled()
            return shutil.copy2(src, dst)

        shutil.copytree(
            ROOT / "_internal",
            helper / "_internal",
            ignore=shutil.ignore_patterns("nvidia"),
            copy_function=copy,
        )
        return work
    except Exception:
        shutil.rmtree(work, ignore_errors=True)
        raise


def switch(root, stage, verify):
    old = stage.parent / "previous"
    old.mkdir()
    moved = []

    def move(a, b):
        a.rename(b)
        moved.append((a, b))

    try:
        move(root / EXE, old / EXE)
        move(root / "_internal", old / "_internal")
        if (old / "_internal/nvidia").exists():
            move(old / "_internal/nvidia", stage / "_internal/nvidia")
        move(stage / "_internal", root / "_internal")
        move(stage / EXE, root / EXE)
        verify()
    except Exception:
        for src, dst in reversed(moved):
            dst.rename(src)
        raise


def launch(work, version):
    subprocess.Popen(
        [work / "runner" / EXE, "--apply-update", str(os.getpid()), version],
        cwd=work,
        env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"),
    )


def wait_exit(pid):
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x100000, False, pid)
    if not handle:
        if ctypes.get_last_error() == 87:
            return
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if kernel.WaitForSingleObject(wintypes.HANDLE(handle), 60000) != 0:
            raise TimeoutError("Закройте LocalWhisper и повторите обновление.")
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))


def diagnose(root, work, version):
    profile = work / "profile"
    env = dict(
        os.environ,
        LOCALWHISPER_HOME=str(profile),
        QT_QPA_PLATFORM="offscreen",
        PYINSTALLER_RESET_ENVIRONMENT="1",
    )
    subprocess.run([root / EXE, "--diagnose"], cwd=root, env=env, timeout=120, check=True)
    report = json.loads((profile / "logs/verification.json").read_text("utf8"))
    if report.get("version") != version or not report.get("ok"):
        raise RuntimeError("Обновлённое приложение не прошло проверку.")


def apply(pid, version):
    work = ROOT.parent
    root = work.parent
    if (
        not getattr(sys, "frozen", False)
        or ROOT.name != "runner"
        or not re.fullmatch(r"[.]lw-update-[a-z0-9_]{8}", work.name)
    ):
        raise RuntimeError("Недопустимая папка обновления.")
    wait_exit(int(pid))
    try:
        switch(root, work / "new", lambda: diagnose(root, work, version))
        status = "ok"
    except Exception:
        import logging

        logging.exception("Update failed")
        if (
            (work / "previous" / EXE).exists()
            or not (root / EXE).is_file()
            or (work / "previous/_internal").exists()
        ):
            raise
        status = "failed"
    subprocess.Popen(
        [root / EXE, "--finish-update", work.name, str(os.getpid()), status],
        cwd=root,
        env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"),
    )
    return 0 if status == "ok" else 1


def finish(name, pid, status):
    if not getattr(sys, "frozen", False) or not re.fullmatch(r"[.]lw-update-[a-z0-9_]{8}", name):
        raise ValueError("Недопустимый путь обновления.")
    wait_exit(int(pid))
    work = ROOT / name
    if not work.is_symlink() and not work.is_junction() and (work / "runner" / EXE).is_file():
        shutil.rmtree(work, ignore_errors=True)
    return status == "ok"
