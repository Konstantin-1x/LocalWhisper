"""Collect notices from the locked wheels, including files outside dist-info."""

import re
import shutil
import sys
from importlib.metadata import distribution
from pathlib import Path

EXTERNAL = {
    "ctranslate2": "CTranslate2.md",
    "tokenizers": "tokenizers.md",
    "sherpa-onnx-core": "sherpa_onnx",
    "nvidia-ml-py": "NVML.txt",
}


def collect(root, dest):
    dest.mkdir(parents=True, exist_ok=True)
    for path in [root / "LICENSE", root / "docs/PRIVACY.md", *sorted((root / "packaging").glob("*.md"))]:
        shutil.copyfile(path, dest / path.name)
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", dest / "Python.txt")
    header = distribution("nvidia-ml-py").locate_file("pynvml.py").read_text("utf8").split("#####")
    if len(header) < 3 or "Redistribution" not in header[1] or "DAMAGE" not in header[1]:
        raise ValueError("Review pynvml.py license header")
    (dest / "NVML.txt").write_text(header[1].strip() + "\n", "utf8", newline="\n")
    rows = []
    for line in (root / "requirements-lock.txt").read_text("utf8").splitlines():
        if "==" not in line:
            continue
        name, version = line.split("==")
        package = distribution(name)
        if package.version != version:
            raise ValueError(line)
        paths = []
        for file in sorted(package.files or [], key=str):
            if not re.match(r"licen[cs]e|notice|copying|copyright|thirdparty", file.name, re.I):
                continue
            if file.is_absolute() or ".." in file.parts:
                raise ValueError(file)
            target = dest / name / file
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(package.locate_file(file), target)
            paths.append(target.relative_to(dest).as_posix())
        if name in EXTERNAL:
            paths.append(EXTERNAL[name])
        if name in ("PySide6_Addons", "PySide6_Essentials", "shiboken6"):
            paths.extend(["LGPL-3.0.md", "GPL-3.0.md"])
        if not paths:
            raise ValueError(f"Missing notice for {line}")
        rows.append(f"{line}  " + ", ".join(paths))
    for path in EXTERNAL.values():
        if not (dest / path).exists():
            raise FileNotFoundError(path)
    (dest / "INDEX.txt").write_text(
        "Build environment (includes development tools)\n" + "\n".join(rows) + "\n",
        "utf8",
        newline="\n",
    )
