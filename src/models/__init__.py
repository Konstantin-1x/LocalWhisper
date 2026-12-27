"""Offline model discovery, verification and revision activation."""

import hashlib
import re
from pathlib import Path
from shutil import disk_usage

from src import core
from src.core import Cancelled, ensure_vad, model_root, vad_ready

from .catalog import INDEX, checked, read_json, write_json

POINTER = ".localwhisper.json"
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


def register_discovered():
    for name in INDEX.copy():
        if name not in MODELS:
            DETAILS[name] = (
                "Из каталога Hugging Face · характеристики проверьте в Benchmark",
                "—",
                "—",
                "—",
            )
            MODELS[name] = size_text(byte_size(name))


register_discovered()
_invalid = set()


def location(name):
    if name not in MODELS:
        raise ValueError(name)
    try:
        saved = read_json(core.SETTINGS_DIR / "locations.json")[name]
        path = Path(saved)
        if path.is_absolute() and path.name.casefold() == name.casefold():
            return path
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        pass
    return model_root() / name


def set_location(name, parent=None):
    """Store a dedicated subdirectory per model, never delete or move old files."""
    if name not in MODELS:
        raise ValueError(name)
    config = core.SETTINGS_DIR / "locations.json"
    locations = read_json(config) if config.exists() else {}
    if not isinstance(locations, dict):
        raise ValueError("Неверные настройки хранилища моделей")
    if parent is None:
        locations.pop(name, None)
    else:
        parent = Path(parent).expanduser().resolve()
        parent.mkdir(parents=True, exist_ok=True)
        dest = parent / name
        if dest.is_symlink() or dest.resolve() != dest or (dest.exists() and not dest.is_dir()):
            raise ValueError("Выберите доступную папку без перенаправлений")
        locations[name] = str(dest)
    write_json(config, locations)


_base = location


def revisions(name):
    base = INDEX[name]
    try:
        data = read_json(_base(name) / POINTER)
        active = checked(name, data["active"])
        previous = checked(name, data["previous"]) if data.get("previous") else None
        return active, previous
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return base, None


def _directory(name, spec):
    root = _base(name)
    if spec["revision"] == INDEX[name]["revision"]:
        return root
    return root / (".lw-" + spec["revision"])


def folder(name):
    if name == "speaker" or not (_base(name) / POINTER).is_file():
        return _base(name)
    return _directory(name, revisions(name)[0])


def _files(name):
    if name == "speaker":
        from src.diarization import ASSETS, EMBEDDER, SEGMENTER_SHA256

        return {"model.onnx": (5_992_913, SEGMENTER_SHA256), EMBEDDER: ASSETS[1][1:]}
    return revisions(name)[0]["files"]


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
    return any(path.is_file() for path in _targets(name)) or any(_versions(name))


def _targets(name, root=None):
    root = root or folder(name)
    for file in _files(name):
        yield root / file
        if name != "speaker":
            yield root / (file + ".part")
    if name == "speaker":
        yield root / "LICENSE"


def _versions(name):
    if name != "speaker":
        root = _base(name)
        for child in root.glob(".lw-*"):
            if (
                re.fullmatch(r"\.lw-[0-9a-f]{40}", child.name)
                and child.is_dir()
                and child.resolve() == root.resolve() / child.name
                and not child.is_symlink()
            ):
                yield child


def _safe_root(name):
    root = _base(name)
    if root.resolve() != root.parent.resolve() / name or root.is_symlink():
        raise OSError("Папка модели перенаправлена. Выберите другой каталог.")
    return root


def remove(name):
    """Delete catalogue files only. Never recurse into a user-selected folder."""
    root = _safe_root(name)
    for directory in [*_versions(name), root]:
        for file in _targets(name, directory):
            if file.is_file():
                file.unlink()
        if directory == root and name != "speaker":
            (root / POINTER).unlink(missing_ok=True)
        _invalid.discard(directory)
        if directory.exists() and not any(directory.iterdir()):
            directory.rmdir()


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
        if not valid(
            root / file, size, digest, cancel, lambda n, offset=done: progress(offset + n, total)
        ):
            _invalid.add(root)
            raise ValueError(f"Проверка не пройдена для {file}. Повторите загрузку.")
        done += size
    _invalid.discard(root)


def _fetch(spec, file, path, size, digest, done, total, progress, cancel):
    url = f"https://huggingface.co/{spec['repo']}/resolve/{spec['revision']}/{file}"
    fetch_file(url, path, size, digest, done, total, progress, cancel)


def fetch_file(url, path, size, digest, done, total, progress, cancel):
    import requests

    file = path.name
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


def download(name, progress, cancel, *, target=None, rollback=False):
    _check(cancel)
    root = _safe_root(name)
    if name == "speaker":
        from src.diarization import download as setup

        setup(progress, cancel)
        verify(name, lambda *_: None, cancel)
        return
    active, previous = revisions(name)
    spec = checked(name, target) if target is not None else active
    if rollback:
        if not previous:
            raise ValueError("Нет предыдущей версии")
        spec = previous
    switch = spec["revision"] != active["revision"]
    if not switch and spec != active:
        raise ValueError("Контрольные суммы загруженной ревизии изменились")
    before = active if switch and installed(name) else None
    dest = _directory(name, spec)
    if dest != root and (dest.is_symlink() or dest.resolve() != root.resolve() / dest.name):
        raise OSError("Недопустимая папка ревизии")
    if not rollback:
        ensure_vad(cancel)
    root = dest
    root.mkdir(parents=True, exist_ok=True)
    total = sum(v[0] for v in spec["files"].values())
    done = 0
    for file, (size, digest) in spec["files"].items():
        _check(cancel)
        path = root / file
        if not valid(path, size, digest, cancel):
            if rollback:
                raise ValueError(f"Предыдущая копия повреждена: {file}")
            _invalid.add(root)
            _fetch(spec, file, path, size, digest, done, total, progress, cancel)
        done += size
        progress(done, total)
    _check(cancel)
    if switch:
        write_json(_base(name) / POINTER, {"active": spec, "previous": before})
    _invalid.discard(root)
