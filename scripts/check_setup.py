"""Exercise the Online Setup download path on loopback without registering an installation."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from scripts.package import digest


def check():
    release = Path(os.getenv("LW_RELEASE", "release/online"))
    for line in (release / "SHA256SUMS.txt").read_text().splitlines():
        expected, name = line.split()
        if digest(release / name) != expected:
            raise ValueError(name)
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path not in ("/app.zip", "/cuda.zip"):
                self.send_error(404)
                return
            requests.append(self.path)
            path = release / self.path[1:]
            self.send_response(200)
            self.send_header("Content-Length", str(path.stat().st_size))
            self.end_headers()
            with path.open("rb") as source:
                shutil.copyfileobj(source, self.wfile, 1024 * 1024)

    with (
        ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server,
        tempfile.TemporaryDirectory(dir="build") as tmp,
    ):
        folder = Path(tmp).resolve()
        target = folder / "installed"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            payloads = Path("build/payloads.iss").read_text("utf8")
            import re

            payloads = re.sub(
                r'https://github.com/[^"]+/', f"http://127.0.0.1:{server.server_port}/", payloads
            )
            if "https:" in payloads:
                raise ValueError("Unexpected remote address")
            setup = Path("packaging/setup.iss").read_text("utf8")
            setup = (
                setup.replace(
                    "AppId=LocalWhisper.Desktop.x64",
                    "AppId=LocalWhisper.IsolatedCheck\nUninstallable=no\nCreateAppDir=yes\nCloseApplications=no",
                )
                .replace("CloseApplications=yes", "")
                .replace("UsePreviousAppDir=yes", "UsePreviousAppDir=no")
            )
            setup = setup.replace(
                r"..\assets\LocalWhisper.ico", str(Path("assets/LocalWhisper.ico").resolve())
            )
            setup = setup.replace(r'#include "..\build\payloads.iss"', payloads).replace(
                r'#include "..\build\runtime.iss"', Path("build/runtime.iss").read_text("utf8")
            )
            setup = setup[: setup.index("[Icons]")] + setup[setup.index("[Run]") :]
            script = folder / "check.iss"
            script.write_text(setup, "utf8")
            compiler = os.getenv("ISCC") or str(Path("build/inno/ISCC.exe").resolve())
            subprocess.run([compiler, "/Q", f"/O{folder}", "/FCheck", script], check=True)
            for mode, tasks, expected in [
                ("cpu", None, ["/app.zip"]),
                ("add-cuda", "cuda", ["/app.zip", "/cuda.zip"]),
                ("gpu", "cuda", ["/app.zip", "/cuda.zip"]),
                ("update", "cuda", ["/app.zip"]),
            ]:
                if mode == "gpu":
                    target = folder / "gpu-install"
                    assert not target.exists()
                requests.clear()
                log = Path(f"build/check-{mode}.log").resolve()
                subprocess.run(
                    [
                        folder / "Check.exe",
                        "/VERYSILENT",
                        "/NORESTART",
                        "/SUPPRESSMSGBOXES",
                        f"/DIR={target}",
                        *([f"/TASKS={tasks}"] if tasks else []),
                        f"/LOG={log}",
                    ],
                    check=True,
                    timeout=240,
                )
                print(mode, requests, flush=True)
                assert sorted(requests) == expected
                assert (target / "_internal/nvidia").exists() == (mode != "cpu")
                if mode in ("cpu", "gpu"):
                    env = dict(
                        os.environ, LOCALWHISPER_HOME=str(folder / mode), QT_QPA_PLATFORM="offscreen"
                    )
                    args = [target / "LocalWhisper.exe", "--diagnose"]
                    if (
                        Path("data/models/large-v3-turbo/model.bin").is_file()
                        and Path("data/sample.wav").is_file()
                    ):
                        settings = folder / mode / "settings"
                        settings.mkdir(parents=True)
                        (settings / "models.txt").write_text(str(Path("data/models").resolve()), "utf8")
                        args += [
                            "--media",
                            str(Path("data/sample.wav").resolve()),
                            "--model",
                            "large-v3-turbo",
                            "--cpu" if mode == "cpu" else "--speakers",
                        ]
                    subprocess.run(args, env=env, check=True, timeout=210)
                    report = json.loads((folder / mode / "logs/verification.json").read_text("utf8"))
                    assert report["ok"] and report["frozen"]
                    if "--media" in args:
                        assert len(set(report["result_routes"])) == 7
                        assert report["offline_guard"] and report["exports"] == 8
                        if mode == "gpu":
                            assert report["runtime"]["cuda"]
                    print(mode, "diagnose OK", report.get("elapsed"), flush=True)
                    if mode == "cpu":
                        subprocess.run(
                            [sys.executable, "-m", "scripts.check_update", target],
                            check=True,
                            timeout=420,
                        )
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    check()
