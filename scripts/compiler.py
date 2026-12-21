"""Fetch a pinned official Inno Setup portable compiler inside the build folder."""

import hashlib
import subprocess
from pathlib import Path
from urllib.request import urlopen


def main():
    exe = Path("build/inno.exe").resolve()
    exe.parent.mkdir(exist_ok=True)
    url = "https://github.com/jrsoftware/issrc/releases/download/is-7_1_1/innosetup-7.1.1-x64.exe"
    digest = "8a5a6711c3766a6e5fb74f280ba0e3551e719ce94538d901fdbd1f8f9920b3f0"
    if not exe.exists():
        with urlopen(url, timeout=120) as response:
            exe.write_bytes(response.read())
    if hashlib.sha256(exe.read_bytes()).hexdigest() != digest:
        raise ValueError("Invalid Inno Setup SHA-256")
    subprocess.run(
        [
            str(exe),
            "/VERYSILENT",
            "/CURRENTUSER",
            "/PORTABLE=1",
            "/NORESTART",
            "/SUPPRESSMSGBOXES",
            "/DIR=" + str(exe.parent / "inno"),
        ],
        check=True,
    )


if __name__ == "__main__":
    main()
