"""Run official installers only on a disposable GitHub-hosted Windows runner."""

import hashlib
import json
import os
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

BASE = "https://github.com/Konstantin-1x/LocalWhisper/releases/download"
SETUP = "LocalWhisper-Online-Setup-x64.exe"
OLD = "0.9.0-rc.5"
NEW = "0.9.0-rc.9"
HASHES = {
    OLD: "da5f83e44094db3dd1853449f8551eabb601d87c9ba42f7f4b00709ff0098058",
    NEW: "a9193457150c476be0157a5c9f1dd5fb1b25af66474f7b28de5a052a445c7851",
}
SILENT = ["/VERYSILENT", "/NORESTART", "/SUPPRESSMSGBOXES"]


def snapshot(db):
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as con:
        assert con.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        jobs = con.execute("SELECT id,path,settings,result,state FROM jobs ORDER BY id").fetchall()
        parts = con.execute("SELECT job,pos,payload FROM segments ORDER BY job,pos").fetchall()
        assert jobs and parts
        return jobs, parts


def install(version, tasks):
    print("Installing", version, tasks)
    setup = Path(os.environ["RUNNER_TEMP"]) / f"{version}.exe"
    subprocess.run(
        ["curl.exe", "-fsSL", "--retry", "3", "-o", setup, f"{BASE}/v{version}/{SETUP}"],
        check=True,
        timeout=120,
    )
    if hashlib.sha256(setup.read_bytes()).hexdigest() != HASHES[version]:
        raise ValueError(f"Unexpected installer digest for {version}")
    log = setup.with_suffix(".log")
    try:
        subprocess.run([setup, *SILENT, f"/TASKS={tasks}", f"/LOG={log}"], check=True, timeout=360)
    except subprocess.SubprocessError:
        if log.exists():
            print(log.read_text("utf-8-sig", errors="replace")[-2000:])
        raise


def diagnose(app, profile, version):
    report = profile / "logs/verification.json"
    report.unlink(missing_ok=True)
    try:
        subprocess.run(
            [
                app,
                "--diagnose",
                "--media",
                Path("data/sample.wav").resolve(),
                "--model",
                "tiny",
                "--cpu",
            ],
            check=True,
            timeout=180,
        )
    finally:
        if report.exists():
            print(report.read_text("utf8"))
    data = json.loads(report.read_text("utf8"))
    assert data["ok"] and data["version"] == version and data["segments"] > 0
    if version == NEW:
        assert len(set(data["result_routes"])) == 7 and data["exports"] == 8


def check():
    if os.getenv("RUNNER_ENVIRONMENT") != "github-hosted" or os.getenv("RUNNER_OS") != "Windows":
        raise RuntimeError("Requires a fresh GitHub-hosted Windows runner")
    root = Path(os.environ["LOCALAPPDATA"])
    profile = root / "LocalWhisper"
    target = root / "Programs/LocalWhisper"
    if profile.exists() or target.exists() or os.getenv("LOCALWHISPER_HOME"):
        raise RuntimeError("Expected a clean profile")
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = target / "LocalWhisper.exe"
    db = profile / "database/history.sqlite3"
    settings = profile / "settings/ui.ini"
    model = profile / "models/tiny/model.bin"
    install(OLD, "tiny,!cuda")
    diagnose(app, profile, OLD)
    old, parts = snapshot(db)
    assert len(old) == 1
    prefs = settings.read_bytes()
    digest = hashlib.sha256(model.read_bytes()).digest()
    install(NEW, "!tiny,!cuda")
    assert settings.read_bytes() == prefs and snapshot(db) == (old, parts)
    assert hashlib.sha256(model.read_bytes()).digest() == digest
    diagnose(app, profile, NEW)
    jobs, segments = snapshot(db)
    assert len(jobs) == 2 and jobs[:1] == old and segments[: len(parts)] == parts
    assert len(segments) > len(parts)
    prefs = settings.read_bytes()
    subprocess.run([target / "unins000.exe", *SILENT], check=True, timeout=120)
    assert not app.exists() and snapshot(db) == (jobs, segments)
    assert settings.read_bytes() == prefs and hashlib.sha256(model.read_bytes()).digest() == digest
    print("Upgrade and silent uninstall preserved history, settings and model")


if __name__ == "__main__":
    check()
