import os
import sys
from pathlib import Path
from dataclasses import dataclass

ROOT = Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parents[2]
DATA = ROOT / 'data'
DATA.mkdir(exist_ok=True)

class Cancelled(Exception):
    pass

@dataclass
class Settings:
    model: str = 'large-v3'
    language: str | None = 'ru'
    compute: str = 'float16'
    batch: int = 8
    beam: int = 5
    vad: bool = True
    words: bool = False
    diarize: bool = False

os.environ.update(HF_HUB_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1', HF_HUB_DISABLE_IMPLICIT_TOKEN='1')
_handles = []
if os.name == 'nt':
    for base in (Path(sys.prefix)/'Lib'/'site-packages', Path(getattr(sys,'_MEIPASS', ROOT))):
        for d in (base/'nvidia').glob('*/bin'):
            _handles.append(os.add_dll_directory(str(d)))
            os.environ['PATH'] = str(d) + os.pathsep + os.environ['PATH']
