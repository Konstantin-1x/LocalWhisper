"""Restore the pinned CUDA payload without running setup or changing system drivers."""

import hashlib
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from src.core import Cancelled
from src.models import fetch_file, valid

URL = "https://github.com/Konstantin-1x/LocalWhisper/releases/download/v0.9.0-rc.5/cuda.zip"
SHA = "62314051df7f019edafb9c10f0e552469abfa1dcee4b0318a657dcbe964dd104"
SIZE = 1324888913
UNPACKED = 2045046368


def install(base, progress, cancel, *, source=None):
    def check():
        if cancel.is_set():
            raise Cancelled()

    check()
    archive = source or base / "cuda.zip"
    target = base / "nvidia"
    if target.is_symlink() or target.is_junction() or archive.is_symlink():
        raise ValueError("Недопустимая ссылка в каталоге CUDA")
    with TemporaryDirectory(dir=base) as work:
        stage = Path(work)
        if shutil.disk_usage(base).free < UNPACKED + (0 if archive.exists() else SIZE):
            raise OSError(
                "Недостаточно места для установки CUDA. Освободите 3,4 ГБ на диске приложения."
            )
        if not archive.exists() and source is None:
            fetch_file(URL, archive, SIZE, SHA, 0, SIZE + UNPACKED, progress, cancel)
        if not valid(archive, SIZE, SHA, cancel):
            if source is None:
                archive.unlink(missing_ok=True)
            raise ValueError("Архив CUDA не прошёл проверку SHA-256.")
        digests = {}
        done = SIZE
        # Only extract an archive matching the trusted release digest.
        with ZipFile(archive) as z:
            for entry in z.infolist():
                path = Path(entry.filename)
                if (
                    path.parts[:2] != ("_internal", "nvidia")
                    or ".." in path.parts
                    or path.suffix != ".dll"
                ):
                    raise ValueError("Недопустимый файл в архиве CUDA")
                dest = stage / path
                dest.parent.mkdir(parents=True, exist_ok=True)
                digest = hashlib.sha256()
                with z.open(entry) as src, dest.open("xb") as out:
                    while block := src.read(1024**2):
                        check()
                        digest.update(block)
                        out.write(block)
                        done += len(block)
                        progress(done, SIZE + UNPACKED)
                digests[dest] = digest.hexdigest()
        check()
        payload = stage / "_internal/nvidia"
        if not target.exists():
            payload.rename(target)
        else:
            changes = []
            for file in payload.rglob("*.dll"):
                dst = target / file.relative_to(payload)
                if (
                    dst.is_symlink()
                    or dst.parent.is_symlink()
                    or dst.parent.parent.is_symlink()
                    or dst.parent.is_junction()
                    or dst.parent.parent.is_junction()
                    or not dst.resolve().is_relative_to(target.resolve())
                ):
                    raise ValueError("Недопустимый путь библиотеки CUDA")
                if not valid(dst, file.stat().st_size, digests[file], cancel):
                    changes.append((file, dst))
            check()
            # Replace each file atomically. Leave the verified ZIP for retry on a sharing violation.
            for file, dst in changes:
                dst.parent.mkdir(parents=True, exist_ok=True)
                try:
                    file.replace(dst)
                except PermissionError as exc:
                    raise OSError(
                        f"Windows не разрешила заменить {dst.name}. Закройте другие копии LocalWhisper и проверьте права на папку приложения. Если файл занят, закройте программу и восстановите CUDA через Online Setup."
                    ) from exc
        if source is None:
            archive.unlink()
