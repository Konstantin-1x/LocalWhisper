"""Build twice from separate PyInstaller work trees and block publication on drift."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from scripts.package import digest, locked_packages, package

ARTIFACTS = (
    "app.zip",
    "cuda.zip",
    "LocalWhisper-Online-Setup-x64.exe",
    "build-info.json",
    "SHA256SUMS.txt",
)


def compare(first, second):
    mismatches = [name for name in ARTIFACTS if digest(first / name) != digest(second / name)]
    if mismatches:
        raise RuntimeError("Non-reproducible artifacts: " + ", ".join(mismatches))


def build(folder, output):
    env = dict(
        os.environ,
        PYTHONHASHSEED="0",
        SOURCE_DATE_EPOCH="1767225600",
        PYINSTALLER_CONFIG_DIR=str(folder / "cache"),
    )
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--workpath",
            folder / "work",
            "--distpath",
            folder / "dist",
            "packaging/LocalWhisper.spec",
        ],
        check=True,
        env=env,
    )
    root = folder / "dist" / "LocalWhisper"
    subprocess.run(
        [root / "LocalWhisper.exe", "--diagnose"],
        env=dict(env, LOCALWHISPER_HOME=str(folder / "profile"), QT_QPA_PLATFORM="offscreen"),
        check=True,
        timeout=150,
    )
    package(root, output)


def main():
    locked_packages()
    Path("build").mkdir(exist_ok=True)
    output = Path(os.getenv("LW_RELEASE", "release/online")).resolve()
    with tempfile.TemporaryDirectory(dir="build") as temp:
        base = Path(temp).resolve()
        for n in (1, 2):
            print(f"Clean build {n}/2", flush=True)
            with tempfile.TemporaryDirectory(dir=base) as work:
                build(Path(work), base / "first" if n == 1 else base / "second")
        compare(base / "first", base / "second")
        output.mkdir(parents=True, exist_ok=True)
        for name in ARTIFACTS:
            (base / "first" / name).replace(output / name)
        print("Both clean builds match:", (output / "SHA256SUMS.txt").read_text(), flush=True)


if __name__ == "__main__":
    main()
