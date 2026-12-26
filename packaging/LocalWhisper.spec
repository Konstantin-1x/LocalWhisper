from pathlib import Path
import sys
from PyInstaller.utils.hooks import collect_dynamic_libs, copy_metadata, collect_submodules
root=Path(SPECPATH).parent
site=Path(sys.prefix)/'Lib'/'site-packages'
bins=[(str(p),str(p.parent.relative_to(site))) for p in (site/'nvidia').glob('*/bin/*.dll') if p.name!='nvblas64_12.dll']
for package in ('ctranslate2','sherpa_onnx','onnxruntime'):
    bins+=collect_dynamic_libs(package)
datas=[(str(root/'src/models/manifest.json'),'src/models'),(str(root/'assets/icon.svg'),'assets')]
datas += [(str(p),'notices') for p in (root/'packaging').glob('*.md')]
for name in ('faster-whisper','huggingface-hub','tokenizers','ctranslate2','sherpa-onnx','av','onnxruntime'):
    datas+=copy_metadata(name)
import re
def canonical(name):
    return re.sub(r"[-_.]+","-",name).lower()
locked={canonical(line.split("==")[0]) for line in (root/"requirements-lock.txt").read_text("utf8").splitlines() if "==" in line}
for p in sorted(site.glob('*.dist-info')):
    if canonical(p.name.rsplit("-",1)[0]) not in locked:
        continue
    for f in p.rglob('*'):
        if f.is_file() and f.name.upper().startswith(('LICENSE','COPYING','NOTICE','COPYRIGHT')):
            datas.append((str(f),str(Path('notices')/f.parent.relative_to(site))))
a=Analysis([str(root/'main.py')],pathex=[str(root)],binaries=bins,datas=datas,
    hiddenimports=['src.diarization.__main__','src.ui.wizard','src.ui.models','PySide6.QtSvg','PySide6.QtMultimedia','PySide6.QtTest','av','sherpa_onnx','pynvml','faster_whisper.vad']+collect_submodules('av'),
    excludes=['torch','tensorflow','matplotlib','IPython','pytest','tkinter','scipy','setuptools','PySide6.QtWebEngineCore'])
a.datas=[f for f in a.datas if not f[0].lower().endswith(('.onnx','.bin','.safetensors','.pt','.tflite'))]
pyz=PYZ(a.pure)
exe=EXE(pyz,a.scripts,[],exclude_binaries=True,name='LocalWhisper',debug=False,strip=False,upx=False,console=False,
    icon=str(root/'assets/LocalWhisper.ico'),version=str(root/'packaging/version.txt'))
coll=COLLECT(exe,a.binaries,a.datas,strip=False,upx=False,name='LocalWhisper')
