"""Public metadata only. The bundled manifest controls hosts, repositories and filenames."""

import json
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import time

from src.core import DATA, Cancelled

INDEX = json.loads(Path(__file__).with_name("manifest.json").read_text(encoding="utf-8"))
CACHE = DATA / "cache" / "catalog.json"
MAX_METADATA = 2 * 1024 * 1024


def checked(name, spec):
    """Reject changed licenses, unknown files, unpinned refs and malformed checksums."""
    base = INDEX[name]
    if (
        spec["repo"] != base["repo"]
        or spec["license"] != base["license"]
        or not re.fullmatch("[0-9a-f]{40}", spec["revision"])
        or set(spec["files"]) != set(base["files"])
    ):
        raise ValueError(f"Неподходящая ревизия {name}")
    files = {}
    for filename in base["files"]:
        size, digest = spec["files"][filename]
        limit = 8 * 1024**3 if filename == "model.bin" else 64 * 1024**2
        if (
            type(size) is not int
            or not 0 < size <= limit
            or not re.fullmatch(
                "[0-9a-f]{64}" if filename == "model.bin" else "[0-9a-f]{40}|[0-9a-f]{64}", digest
            )
        ):
            raise ValueError(f"Неверные метаданные {name} / {filename}")
        files[filename] = [size, digest]
    if spec["revision"] == base["revision"] and files != base["files"]:
        raise ValueError(f"Изменены контрольные суммы закреплённой версии {name}")
    return {**base, "revision": spec["revision"], "files": files}


def parse(name, raw):
    base = INDEX[name]
    files = {}
    for entry in raw["siblings"]:
        filename = entry["rfilename"]
        if filename not in base["files"]:
            continue
        if filename in files:
            raise ValueError("Повторяющееся имя файла")
        size = entry["size"]
        if "lfs" in entry:
            if entry["lfs"]["size"] != size:
                raise ValueError("Неверный размер LFS")
            digest = entry["lfs"]["sha256"]
        else:
            digest = entry["blobId"]
        files[filename] = [size, digest]
    return checked(
        name,
        {
            "repo": raw["id"],
            "license": raw["cardData"]["license"].upper(),
            "revision": raw["sha"],
            "files": files,
        },
    )


def write_json(path, payload):
    path.parent.mkdir(exist_ok=True, parents=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        source = Path(tmp.name)
    try:
        source.write_text(json.dumps(payload), encoding="utf8")
        source.replace(path)
    finally:
        source.unlink(missing_ok=True)


def read_json(path):
    if path.stat().st_size > MAX_METADATA:
        raise ValueError("Превышен лимит метаданных")
    return json.loads(path.read_text("utf8"))


def cached():
    try:
        payload = read_json(CACHE)
        if not 0 < payload["checked"] <= time() + 60:
            raise ValueError("Неверная дата проверки")
        return {key: checked(key, payload["models"][key]) for key in INDEX}, payload["checked"]
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return {}, 0


def refresh(cancel):
    """Publish a complete snapshot atomically. No auth, redirects, media or user identifiers."""
    import requests

    result = {}
    with requests.Session() as session:
        session.trust_env = False
        for name, base in INDEX.items():
            if cancel.is_set():
                raise Cancelled()
            url = f"https://huggingface.co/api/models/{base['repo']}?blobs=true"
            with session.get(url, stream=True, timeout=(5, 8), allow_redirects=False) as response:
                response.raise_for_status()
                if response.status_code != 200:
                    raise ValueError(f"Неожиданный ответ HTTP {response.status_code}")
                data = bytearray()
                for block in response.iter_content(65536):
                    if cancel.is_set():
                        raise Cancelled()
                    data.extend(block)
                    if len(data) > MAX_METADATA:
                        raise ValueError("Превышен лимит метаданных")
                result[name] = parse(name, json.loads(data))
    if cancel.is_set():
        raise Cancelled()
    now = int(time())
    write_json(CACHE, {"models": result, "checked": now})
    return result, now
