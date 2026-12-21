"""Only explicit installation contacts the model host."""
import hashlib
import json
from pathlib import Path
from src.core import DATA, Cancelled

INDEX = json.loads(Path(__file__).with_name('manifest.json').read_text())
MODELS = {name: f"{sum(v[0] for v in spec['files'].values())/1e9:.2f} ГБ"
          for name, spec in INDEX.items()}
MODELS['speaker'] = '47 МБ'


def folder(name):
    if name not in MODELS:
        raise ValueError(name)
    return DATA / 'models' / name


def installed(name):
    if name == 'speaker':
        from src.diarization import installed as ready
        return ready()
    try:
        return all((folder(name)/file).stat().st_size == size
                   for file, (size, _) in INDEX[name]['files'].items())
    except OSError:
        return False


def valid(path, size, digest):
    if not path.exists() or path.stat().st_size != size:
        return False
    h = hashlib.sha256() if len(digest) == 64 else hashlib.sha1(f'blob {size}\0'.encode())
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(2**20), b''):
            h.update(chunk)
    return h.hexdigest() == digest


def download(name, progress, cancel):
    if name == 'speaker':
        from src.diarization import download as setup
        return setup(progress, cancel)
    import requests
    spec = INDEX[name]
    dest = folder(name)
    dest.mkdir(parents=True, exist_ok=True)
    total = sum(v[0] for v in spec['files'].values())
    done = 0
    for file, (size, digest) in spec['files'].items():
        if cancel.is_set():
            raise Cancelled()
        path = dest / file
        if not valid(path, size, digest):
            partial = dest / (file + '.part')
            offset = partial.stat().st_size if partial.exists() else 0
            if offset >= size:
                offset = 0
            url = f"https://huggingface.co/{spec['repo']}/resolve/{spec['revision']}/{file}"
            headers = {'Range': f'bytes={offset}-'} if offset else {}
            with requests.get(url, headers=headers, stream=True, timeout=(10,60)) as r:
                r.raise_for_status()
                if r.status_code != 206:
                    offset = 0
                with partial.open('ab' if offset else 'wb') as out:
                    for block in r.iter_content(512*1024):
                        if cancel.is_set():
                            raise Cancelled()
                        out.write(block)
                        progress(done + out.tell(), total)
            if not valid(partial, size, digest):
                partial.unlink()
                raise ValueError(f'Ошибка проверки файла {file}. Повторите загрузку.')
            partial.replace(path)
        done += size
        progress(done, total)
