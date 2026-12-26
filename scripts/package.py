"""Build release artifacts from a clean onedir bundle."""

import hashlib
import importlib.metadata
import json
import os
import platform
import shutil
import subprocess
import zipfile
from pathlib import Path

from src.core import VERSION


def package():
    root = Path(os.getenv("LW_DIST", "dist/LocalWhisper"))
    release = Path("release/online")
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
    subprocess.run([compiler, "/Q", "packaging/setup.iss"], check=True)
    setup = release / "LocalWhisper-Online-Setup-x64.exe"
    if setup.stat().st_size > 15_000_000:
        raise ValueError("Unexpected embedded payload")
    manifest = release / "build-info.json"
    manifest.write_text(
        json.dumps(
            dict(
                version=VERSION,
                commit=os.getenv("GITHUB_SHA", "local"),
                python=platform.python_version(),
                packages={d.name: d.version for d in importlib.metadata.distributions()},
                payloads={p.name: digest(p) for p in artifacts},
            ),
            indent=2,
            sort_keys=True,
        ),
        "utf8",
    )
    with (release / "SHA256SUMS.txt").open("w", encoding="ascii", newline="\n") as out:
        for item in [setup, *artifacts, manifest]:
            print(digest(item), item.name, sep="  ", file=out)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


if __name__ == "__main__":
    package()
