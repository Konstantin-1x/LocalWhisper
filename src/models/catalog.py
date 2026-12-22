"""Opt-in Hugging Face catalogue with pinned local baselines for offline use."""

import json
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import time

from src.core import DATA, Cancelled

BUNDLED = json.loads(Path(__file__).with_name("manifest.json").read_text(encoding="utf-8"))
INDEX = BUNDLED.copy()
CACHE = DATA / "cache" / "catalog.json"
DISCOVERED = DATA / "settings" / "discovered-models.json"
PUBLISHERS = tuple(dict.fromkeys(spec["repo"].split("/")[0] for spec in BUNDLED.values()))
REQUIRED = {"config.json", "tokenizer.json", "model.bin"}
VOCAB = {"vocabulary.txt", "vocabulary.json"}
ALLOWED = REQUIRED | VOCAB | {"preprocessor_config.json"}
MAX_METADATA = 2 * 1024 * 1024


def checked(name, spec, *, base=None):
    """Reject changed licenses, unknown files, unpinned refs and malformed checksums."""
    if base is None:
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


def parse(name, raw, *, base=None):
    if base is None:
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
        base=base,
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


def _name(repo):
    owner, _, suffix = repo.partition("/faster-whisper-")
    if (
        owner not in PUBLISHERS
        or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}", suffix)
        or re.fullmatch(r"speaker|silero|con|prn|aux|nul|com[0-9]|lpt[0-9]", suffix)
    ):
        raise ValueError("Неизвестный источник модели")
    return suffix


def _baseline(name, repo, names):
    if (
        _name(repo) != name
        or name in BUNDLED
        or not REQUIRED <= names <= ALLOWED
        or len(names & VOCAB) != 1
    ):
        raise ValueError("Неподдерживаемая модель")
    return {"repo": repo, "license": "MIT", "files": dict.fromkeys(sorted(names)), "revision": None}


def _restore():
    # The original revision identifies the installation at the root of the model folder.
    # It must survive cache cleanup, subsequent updates and delisting by the publisher.
    try:
        saved = read_json(DISCOVERED)
    except (OSError, ValueError, RecursionError):
        return
    if isinstance(saved, dict):
        for name, spec in saved.items():
            try:
                base = _baseline(name, spec["repo"], set(spec["files"]))
                INDEX[name] = checked(name, spec, base=base)
            except (ValueError, TypeError, KeyError, AttributeError):
                continue


_restore()


def _get(session, path, cancel):
    if cancel.is_set():
        raise Cancelled()
    url = "https://huggingface.co/api/models" + path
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
        return json.loads(data)


def _discover(session, cancel, result):
    import requests

    for owner in PUBLISHERS:
        rows = _get(session, f"?author={owner}&search=faster-whisper&limit=100", cancel)
        if not isinstance(rows, list):
            raise ValueError("Неверный ответ каталога")
        for entry in rows[:100]:
            try:
                repo = entry["id"]
                name = _name(repo)
                if (
                    name in BUNDLED
                    or not repo.startswith(owner + "/")
                    or entry.get("private")
                    or entry.get("gated")
                    or entry.get("library_name") != "ctranslate2"
                    or entry.get("pipeline_tag") != "automatic-speech-recognition"
                    or not {"ru", "en", "license:mit"} <= set(entry["tags"])
                ):
                    continue
                if name in INDEX and INDEX[name]["repo"] != repo:
                    continue
                raw = _get(session, f"/{repo}?blobs=true", cancel)
                if raw.get("private") or raw.get("gated") or raw["id"] != repo:
                    continue
                names = {item["rfilename"] for item in raw["siblings"]} & ALLOWED
                base = INDEX.get(name) or _baseline(name, repo, names)
                result[name] = parse(name, raw, base=base)
            except (ValueError, TypeError, KeyError, AttributeError, requests.RequestException):
                # A broken or delisted optional repository cannot evict an installed model.
                continue


def refresh(cancel):
    """Publish a complete snapshot atomically. No auth, redirects, media or user identifiers."""
    import requests

    result = {}
    with requests.Session() as session:
        session.trust_env = False
        for name, base in BUNDLED.items():
            result[name] = parse(name, _get(session, f"/{base['repo']}?blobs=true", cancel))
        previous, _ = cached()
        extras = {name: spec for name, spec in INDEX.items() if name not in BUNDLED}
        result.update({name: previous.get(name, spec) for name, spec in extras.items()})
        _discover(session, cancel, result)
    if cancel.is_set():
        raise Cancelled()
    now = int(time())
    additions = {name: spec for name, spec in result.items() if name not in INDEX}
    if additions:
        write_json(DISCOVERED, extras | additions)
    write_json(CACHE, {"models": result, "checked": now})
    INDEX.update(additions)
    return result, now
