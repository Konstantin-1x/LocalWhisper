"""Pinned catalogue. Only an explicit download may contact a model host."""

import hashlib
import json
from pathlib import Path
from shutil import disk_usage

from src.core import Cancelled, ensure_vad, model_root, vad_ready

INDEX = json.loads(Path(__file__).with_name("manifest.json").read_text(encoding="utf-8"))
# Guidance, not measured scores or hard VRAM limits.
DETAILS = {
    "tiny": ("Быстрая проверка на коротких записях", "Базовое", "Наивысшая", "≈ 1 ГБ"),
    "base": ("Черновики при небольшом объёме памяти", "Базовое", "Очень высокая", "≈ 1 ГБ"),
    "small": ("Чистая речь и короткие заметки", "Среднее", "Высокая", "≈ 2 ГБ"),
    "medium": ("Разговорная речь и лекции", "Высокое", "Средняя", "≈ 5 ГБ"),
    "large-v3": ("Сложные записи и многоязычная речь", "Наивысшее", "Ниже средней", "≈ 10 ГБ"),
    "large-v3-turbo": ("Длинные записи и быстрая расшифровка", "Высокое", "Высокая", "≈ 6 ГБ"),
    "speaker": ("Разделение по говорящим · sherpa-onnx", "Зависит от речи", "Зависит от CPU", "CPU"),
}


def byte_size(name):
    if name == "speaker":
        from src.diarization import ASSETS

        return sum(asset[1] for asset in ASSETS)
    return sum(v[0] for v in INDEX[name]["files"].values())


def size_text(n):
    return f"{n / 1e9:.2f} ГБ" if n >= 10**9 else f"{n / 1e6:.1f} МБ"


MODELS = {name: size_text(byte_size(name)) for name in DETAILS}
_invalid = set()


def folder(name):
    if name not in MODELS:
        raise ValueError(name)
    return model_root() / name


def _files(name):
    if name == "speaker":
        from src.diarization import ASSETS, EMBEDDER, SEGMENTER_SHA256

        return {"model.onnx": (5_992_913, SEGMENTER_SHA256), EMBEDDER: ASSETS[1][1:]}
    return INDEX[name]["files"]


def installed(name):
    root = folder(name)
    if root in _invalid:
        return False
    try:
        if name == "speaker":
            from src.diarization import installed as ready

            return ready()
        return vad_ready() and all(
            (root / file).is_file() and (root / file).stat().st_size == size
            for file, (size, _) in _files(name).items()
        )
    except OSError:
        return False


def present(name):
    return any(path.is_file() for path in _targets(name))


def _targets(name):
    root = folder(name)
    for file in _files(name):
        yield root / file
        if name != "speaker":
            yield root / (file + ".part")
    if name == "speaker":
        yield root / "LICENSE"


def _safe_root(name):
    root = folder(name)
    if root.resolve().parent != model_root().resolve() or root.is_symlink():
        raise OSError("Папка модели перенаправлена. Выберите другой каталог.")
    return root


def remove(name):
    """Delete catalogue files only. Never recurse into a user-selected folder."""
    root = _safe_root(name)
    for file in _targets(name):
        if file.is_file():
            file.unlink()
    _invalid.discard(root)
    if root.exists() and not any(root.iterdir()):
        root.rmdir()


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise Cancelled()


def valid(path, size, digest, cancel=None, progress=None):
    if not path.is_file() or path.stat().st_size != size:
        return False
    h = hashlib.sha256() if len(digest) == 64 else hashlib.sha1(f"blob {size}\0".encode())
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(2**20), b""):
            _check(cancel)
            h.update(chunk)
            if progress:
                progress(stream.tell())
    return h.hexdigest() == digest


def verify(name, progress, cancel):
    root = folder(name)
    files = _files(name)
    total = sum(v[0] for v in files.values())
    done = 0
    for file, (size, digest) in files.items():
        _check(cancel)
        if not valid(root / file, size, digest, cancel, lambda n: progress(done + n, total)):
            _invalid.add(root)
            raise ValueError(f"Проверка не пройдена для {file}. Повторите загрузку.")
        done += size
    _invalid.discard(root)


def _fetch(spec, file, path, size, digest, done, total, progress, cancel):
    import requests

    partial = path.with_name(file + ".part")
    if partial.is_symlink() or (partial.exists() and partial.stat().st_nlink > 1):
        raise OSError(f"Недопустимая ссылка на временный файл {file}")
    offset = partial.stat().st_size if partial.exists() else 0
    if offset >= size:
        if valid(partial, size, digest, cancel):
            partial.replace(path)
            return
        offset = 0
    if disk_usage(path.parent).free < size - offset:
        raise OSError("Недостаточно свободного места. Выберите другой каталог.")
    url = f"https://huggingface.co/{spec['repo']}/resolve/{spec['revision']}/{file}"
    headers = {"Range": f"bytes={offset}-"} if offset else {}
    with requests.get(url, headers=headers, stream=True, timeout=(10, 20)) as response:
        response.raise_for_status()
        if response.status_code == 206:
            if response.headers.get("Content-Range") != f"bytes {offset}-{size - 1}/{size}":
                raise ValueError(f"Некорректный диапазон для {file}. Повторите загрузку.")
        elif response.status_code == 200:
            offset = 0
        else:
            raise ValueError(f"Неожиданный ответ HTTP {response.status_code}")
        _check(cancel)
        progress(done + offset, total)
        with partial.open("ab" if offset else "wb") as out:
            for block in response.iter_content(256 * 1024):
                _check(cancel)
                if out.tell() + len(block) > size:
                    raise ValueError(f"Превышен размер файла {file}.")
                out.write(block)
                progress(done + out.tell(), total)
    if partial.stat().st_size < size:
        raise OSError(f"Загрузка {file} прервалась. Нажмите «Продолжить».")
    if not valid(partial, size, digest, cancel):
        partial.unlink()
        raise ValueError(f"Ошибка проверки {file}. Повторите загрузку.")
    partial.replace(path)


def download(name, progress, cancel):
    _check(cancel)
    root = _safe_root(name)
    if name == "speaker":
        from src.diarization import download as setup

        setup(progress, cancel)
        verify(name, lambda *_: None, cancel)
        return
    ensure_vad(cancel)
    root.mkdir(parents=True, exist_ok=True)
    total = byte_size(name)
    done = 0
    for file, (size, digest) in _files(name).items():
        _check(cancel)
        path = root / file
        if not valid(path, size, digest, cancel):
            _invalid.add(root)
            _fetch(INDEX[name], file, path, size, digest, done, total, progress, cancel)
        done += size
        progress(done, total)
    _invalid.discard(root)
