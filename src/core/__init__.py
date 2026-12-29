import os
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = (
    Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[2]
)
VERSION = "0.9.0-rc.10"
LEGACY = ROOT / "data"
DATA = Path(
    os.environ.get("LOCALWHISPER_HOME")
    or Path(os.environ.get("LOCALAPPDATA", Path.home())) / "LocalWhisper"
).resolve()
SETTINGS_DIR = DATA / "settings"
TEMP = DATA / "temp"
for subdir in ("models", "cache", "logs", "database", "settings", "temp"):
    (DATA / subdir).mkdir(parents=True, exist_ok=True)


def model_root():
    config = SETTINGS_DIR / "models.txt"
    if config.is_file():
        return Path(config.read_text("utf8").strip())
    if (
        not os.environ.get("LOCALWHISPER_HOME")
        and not getattr(sys, "frozen", False)
        and (LEGACY / "models").is_dir()
    ):
        return LEGACY / "models"
    return DATA / "models"


def set_model_root(path):
    directory = Path(path).expanduser().resolve()
    directory.mkdir(exist_ok=True, parents=True)
    tmp = SETTINGS_DIR / "models.tmp"
    tmp.write_text(str(directory), "utf8")
    tmp.replace(SETTINGS_DIR / "models.txt")


VAD_FILE = "silero_vad_v6.onnx"
VAD_HASH = "4cbf549b8326f60f80f2536d9eefeb450a9abe83365a098031c89719f1be17d2"


def vad_ready():
    if not getattr(sys, "frozen", False):
        return True
    path = model_root() / "silero" / VAD_FILE
    return path.is_file() and path.stat().st_size == 1245151


def ensure_vad(cancel):
    import hashlib

    if not getattr(sys, "frozen", False):
        return
    path = model_root() / "silero" / VAD_FILE
    if vad_ready() and hashlib.sha256(path.read_bytes()).hexdigest() == VAD_HASH:
        return
    import requests

    url = (
        "https://raw.githubusercontent.com/SYSTRAN/faster-whisper/v1.2.1/faster_whisper/assets/"
        + VAD_FILE
    )
    response = requests.get(url, timeout=(12, 60))
    response.raise_for_status()
    if cancel.is_set():
        raise Cancelled()
    if hashlib.sha256(response.content).hexdigest() != VAD_HASH:
        raise ValueError("Неверная контрольная сумма Silero VAD")
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(".part")
    tmp.write_bytes(response.content)
    tmp.replace(path)


class Cancelled(Exception):
    pass


@dataclass
class Settings:
    model: str = "large-v3"
    language: str | None = "ru"
    compute: str = "float16"
    batch: int = 8
    beam: int = 5
    vad: bool = True
    words: bool = False
    diarize: bool = False
    device: str = "cuda:0"
    calibrate: bool = False
    hotwords: str = ""
    speaker_count: int = 0


os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", HF_HUB_DISABLE_IMPLICIT_TOKEN="1")
_handles = []


def register_cuda(base):
    if os.name == "nt":
        for d in (base / "nvidia").glob("*/bin"):
            _handles.append(os.add_dll_directory(str(d)))
            os.environ["PATH"] = str(d) + os.pathsep + os.environ["PATH"]


RUNTIME_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.prefix) / "Lib" / "site-packages"))
register_cuda(RUNTIME_DIR)
