from pathlib import Path
import sys
from PyInstaller.utils.hooks import collect_dynamic_libs, copy_metadata, collect_submodules
root=Path(SPECPATH).parent
sys.path.insert(0, str(root))
from scripts.notices import collect
notices=Path(workpath)/'notices'
collect(root, notices)
site=Path(sys.prefix)/'Lib'/'site-packages'
bins=[(str(p),str(p.parent.relative_to(site))) for p in (site/'nvidia').glob('*/bin/*.dll') if p.name!='nvblas64_12.dll']
for package in ('ctranslate2','sherpa_onnx','onnxruntime'):
    bins+=collect_dynamic_libs(package)
datas=[(str(root/'src/models/manifest.json'),'src/models'),(str(root/'assets/icon.svg'),'assets')]
datas.append((str(notices),'notices'))
for name in ('faster-whisper','huggingface-hub','tokenizers','ctranslate2','sherpa-onnx','av','onnxruntime'):
    datas+=copy_metadata(name)
a=Analysis([str(root/'main.py')],pathex=[str(root)],binaries=bins,datas=datas,
    hiddenimports=['src.diarization.__main__','src.ui.wizard','src.ui.models','PySide6.QtSvg','PySide6.QtMultimedia','PySide6.QtTest','av','sherpa_onnx','pynvml','faster_whisper.vad']+collect_submodules('av'),
    excludes=['torch','tensorflow','matplotlib','IPython','pytest','tkinter','scipy','setuptools','PySide6.QtWebEngineCore'])
# The application uses native Windows input, not the optional GPL-only Qt keyboard.
a.binaries=[f for f in a.binaries if 'virtualkeyboard' not in f[0].lower()]
# CTranslate2 ships another cuDNN loader. Use only the matched NVIDIA runtime.
a.binaries=[f for f in a.binaries if Path(f[0]).name.lower() != 'cudnn64_9.dll'
            or Path(f[0]).parts[0].lower() == 'nvidia']
a.datas=[f for f in a.datas if not f[0].lower().endswith(('.onnx','.bin','.safetensors','.pt','.tflite'))]
pyz=PYZ(a.pure)
exe=EXE(pyz,a.scripts,[],exclude_binaries=True,name='LocalWhisper',debug=False,strip=False,upx=False,console=False,
    icon=str(root/'assets/LocalWhisper.ico'),version=str(root/'packaging/version.txt'))
coll=COLLECT(exe,a.binaries,a.datas,strip=False,upx=False,name='LocalWhisper')
