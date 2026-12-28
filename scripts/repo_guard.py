"""Review the Git index or every reachable tree before publishing."""

import re
import subprocess
import sys
from pathlib import PurePosixPath


def git(*args):
    return subprocess.check_output(["git", *args])


def check():
    seen = set()
    trees = git("rev-list", "--all").decode().splitlines() if "--history" in sys.argv else []
    invalid = set()
    for commit in [None, *trees]:
        listing = git("ls-tree", "-rz", commit) if commit else git("ls-files", "--stage", "-z")
        for entry in listing.split(b"\0"):
            if not entry:
                continue
            meta, raw = entry.split(b"\t", 1)
            oid = meta.split()[2 if commit else 1].decode()
            name = raw.decode("utf8")
            path = PurePosixPath(name.lower())
            if (name, oid) in seen:
                continue
            seen.add((name, oid))
            permitted = {
                ".py",
                ".md",
                ".ps1",
                ".iss",
                ".spec",
                ".ini",
                ".toml",
                ".yml",
                ".cmd",
                ".svg",
                ".ico",
                ".png",
                ".json",
                ".csv",
                ".txt",
            }
            if (
                (
                    path.suffix not in permitted
                    and name not in (".gitignore", ".gitattributes", "LICENSE")
                )
                or any(
                    part
                    in (
                        "data",
                        "dist",
                        "build",
                        "release",
                        ".env",
                        ".venv",
                        ".idea",
                        ".vscode",
                        "__pycache__",
                    )
                    for part in path.parts
                )
                or re.search(r"credential|secret|\.env|\btoken\b|private.key", str(path))
            ):
                invalid.add(name)
            if path.suffix in (".json", ".txt", ".csv") and name not in {
                "requirements.txt",
                "requirements-build.txt",
                "requirements-lock.txt",
                "packaging/version.txt",
                "scripts/speech.txt",
                "src/models/manifest.json",
                "docs/installed.txt",
                "docs/results.json",
                "docs/results.csv",
                "docs/desktop-check.json",
                "docs/diagnostics.json",
                "docs/stress.json",
            }:
                invalid.add(name)
            if int(git("cat-file", "-s", oid)) > 2000000:
                invalid.add(name)
                continue
            data = git("cat-file", "blob", oid)
            if re.search(
                rb"(?:gh[pousr]_[A-Za-z0-9_]{24,}|github_pat_[\w]{20,}|hf_[a-zA-Z0-9]{20,}|AKIA[A-Z0-9]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|[A-Za-z]:[\\/]+Users[\\/]+[^\\/\s]+)",
                data,
                re.I,
            ):
                invalid.add(name)
            if path.suffix not in {".png", ".ico"} and b"\0" in data:
                invalid.add(name)
    if invalid:
        raise SystemExit("Review files: " + ", ".join(sorted(invalid)))
    print(f"Checked {len(seen)} file revisions across {len(trees)} commits and index")


if __name__ == "__main__":
    check()
