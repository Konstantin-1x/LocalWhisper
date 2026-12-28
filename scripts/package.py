"""Build release artifacts from a clean onedir bundle."""

import hashlib
import importlib.metadata
import json
import os
import platform
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

from src.core import VERSION


def locked_packages():
    """Only describe dependencies of this release, excluding host tools."""
    packages = {}
    for line in Path("requirements-lock.txt").read_text("utf8").splitlines():
        if line and not line.startswith("#"):
            name, expected = line.split("==")
            actual = importlib.metadata.version(name)
            if actual != expected:
                raise ValueError(f"{name}: expected {expected}, installed {actual}")
            packages[name] = actual
    return packages


def revision():
    sha = os.getenv("GITHUB_SHA")
    if not sha:
        sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        if subprocess.check_output(["git", "status", "--porcelain"], text=True).strip():
            return sha + "-dirty"
    if not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError("Invalid commit")
    return sha


def package(root=None, release=Path("release/online")):
    root = root or Path(os.getenv("LW_DIST", "dist/LocalWhisper"))
    locked_packages()
    release.mkdir(exist_ok=True, parents=True)
    exe = root / "LocalWhisper.exe"
    if not exe.exists():
        raise FileNotFoundError(exe)
    import pefile

    with pefile.PE(str(exe)) as binary:
        info = binary.FileInfo[0][0].StringTable[0].entries
        if info[b"ProductVersion"].decode() != VERSION:
            raise ValueError("Rebuild LocalWhisper.exe for the current version")
        subsystem = binary.OPTIONAL_HEADER.Subsystem
    if subsystem != 2:
        raise RuntimeError("Expected a Windows GUI executable")
    files = [f for f in root.rglob("*") if f.is_file()]
    notices = root / "_internal/notices"
    for name in ("LICENSE", "INDEX.txt", "PRIVACY.md", "THIRD_PARTY.md", "Python.txt", "NVML.txt"):
        if not (notices / name).is_file():
            raise ValueError(f"Missing release notice: {name}")
    for file in files:
        if "virtualkeyboard" in file.name.lower():
            raise ValueError(f"Unexpected Qt Virtual Keyboard component: {file}")
        if file.name.lower().startswith("cudnn") and file.suffix.lower() == ".dll":
            if file.relative_to(root).parts[:2] != ("_internal", "nvidia"):
                raise ValueError(f"cuDNN outside the optional runtime: {file}")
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
    parts = {"app": [], "cuda": []}
    for file in sorted(files):
        rel = file.relative_to(root)
        parts["cuda" if rel.parts[:2] == ("_internal", "nvidia") else "app"].append(file)
    url = f"https://github.com/Konstantin-1x/LocalWhisper/releases/download/v{VERSION}"
    entries = []
    checks = []
    artifacts = []
    for name, members in parts.items():
        if not members:
            raise ValueError(f"No {name} payload")
        archive = release / (name + ".zip")
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for f in members:
                rel = f.relative_to(root)
                info = zipfile.ZipInfo(rel.as_posix())
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0x20
                info.create_system = 0
                with f.open("rb") as src, z.open(info, "w") as dest:
                    shutil.copyfileobj(src, dest, 1024 * 1024)
                if name == "cuda":
                    checks.append(
                        f"  if not Matches(ExpandConstant('{{app}}\\{rel}'), '{digest(f)}') then exit;"
                    )
        if archive.stat().st_size >= 2**31:
            raise ValueError("Artifact larger than 2 GiB")
        artifacts.append(archive)
        size = sum(f.stat().st_size for f in members)
        condition = "; Tasks: cuda; Check: ShouldDownloadCuda" if name == "cuda" else ""
        entries.append(
            f'Source: "{url}/{archive.name}"; DestName: "{archive.name}"; DestDir: "{{app}}"; Hash: "{digest(archive)}"; ExternalSize: {size}; Flags: external download extractarchive recursesubdirs ignoreversion{condition}'
        )
    Path("build/payloads.iss").write_text("\n".join(entries) + "\n", "utf8")
    Path("build/runtime.iss").write_text(
        """function Matches(Path, Expected: String): Boolean;
begin
  Result := False;
  if FileExists(Path) then
    Result := CompareText(GetSHA256OfFile(Path), Expected) = 0;
end;
function NeedCuda: Boolean;
begin
  Result := True;
"""
        + "\n".join(checks)
        + "\n  Result := False;\nend;\n",
        "utf8",
    )
    compile_setup(release, artifacts)


def compile_setup(release, artifacts):
    compiler = (
        os.environ.get("ISCC") or shutil.which("ISCC.exe") or str(Path("build/inno/ISCC.exe").resolve())
    )
    subprocess.run([compiler, "/Q", f"/O{release.resolve()}", "packaging/setup.iss"], check=True)
    setup = release / "LocalWhisper-Online-Setup-x64.exe"
    if setup.stat().st_size > 15_000_000:
        raise ValueError("Unexpected embedded payload")
    manifest = release / "build-info.json"
    manifest.write_text(
        json.dumps(
            dict(
                version=VERSION,
                commit=revision(),
                python=platform.python_version(),
                packages=locked_packages(),
                payloads={p.name: digest(p) for p in artifacts},
            ),
            indent=2,
            sort_keys=True,
        ),
        "utf8",
        newline="\n",
    )
    with (release / "SHA256SUMS.txt").open("w", encoding="ascii", newline="\n") as out:
        for item in [setup, *artifacts, manifest]:
            print(digest(item), item.name, sep="  ", file=out)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


if __name__ == "__main__":
    package()
