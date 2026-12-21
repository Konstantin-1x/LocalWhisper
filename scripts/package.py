"""Build release artifacts from a clean onedir bundle."""

import hashlib
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path


def package():
    root = Path("dist/LocalWhisper")
    release = Path("release")
    release.mkdir(exist_ok=True)
    exe = root / "LocalWhisper.exe"
    if not exe.exists():
        raise FileNotFoundError(exe)
    import pefile

    if pefile.PE(str(exe), fast_load=True).OPTIONAL_HEADER.Subsystem != 2:
        raise RuntimeError("Expected a Windows GUI executable")
    files = [f for f in root.rglob("*") if f.is_file()]
    for file in files:
        if file.suffix.lower() in {
            ".bin",
            ".pt",
            ".pth",
            ".ckpt",
            ".safetensors",
            ".onnx",
            ".wav",
            ".mp3",
            ".mp4",
            ".sqlite3",
            ".db",
            ".log",
            ".gguf",
        }:
            raise ValueError(f"Unexpected file: {file}")
    archive = release / "LocalWhisper-Portable-x64.zip"
    setup = release / "LocalWhisper-Setup-x64.exe"
    compiler = (
        os.environ.get("ISCC") or shutil.which("ISCC.exe") or str(Path("build/inno/ISCC.exe").resolve())
    )
    if "--skip-setup" not in sys.argv:
        subprocess.run([compiler, "/Q", "packaging/setup.iss"], check=True)
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
        for f in sorted(files):
            z.write(f, f.relative_to(root.parent))
    with (release / "SHA256SUMS.txt").open("w", encoding="ascii", newline="\n") as out:
        for item in (archive, setup):
            if item.stat().st_size >= 2**31:
                raise ValueError("Artifact larger than 2 GiB")
            with item.open("rb") as f:
                print(hashlib.file_digest(f, "sha256").hexdigest(), item.name, sep="  ", file=out)


if __name__ == "__main__":
    package()
