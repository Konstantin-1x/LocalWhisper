"""Transactional local history. Connections never cross Qt thread boundaries."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from src.core import DATA, LEGACY


class History:
    def __init__(self, database: Path | None = None):
        self.database = database or DATA / "database" / "history.sqlite3"
        self.database.parent.mkdir(parents=True, exist_ok=True)
        if database is None and not self.database.exists():
            import os
            import sys

            old = LEGACY / "history.sqlite3"
            if (
                not getattr(sys, "frozen", False)
                and not os.getenv("LOCALWHISPER_HOME")
                and old.is_file()
            ):
                with (
                    closing(sqlite3.connect(old.as_uri() + "?mode=ro", uri=True)) as src,
                    closing(sqlite3.connect(self.database)) as dest,
                ):
                    src.backup(dest)
        with self._connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    path TEXT NOT NULL,
                    created TEXT DEFAULT (datetime('now', 'localtime')),
                    model TEXT NOT NULL,
                    settings TEXT NOT NULL,
                    result TEXT NOT NULL
                )
            """)

    @contextmanager
    def _connection(self):
        with closing(sqlite3.connect(self.database, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def save(self, path: str, settings: dict, result: dict) -> int:
        with self._connection() as db:
            cursor = db.execute(
                "INSERT INTO jobs (path, model, settings, result) VALUES (?, ?, ?, ?)",
                (
                    str(path),
                    settings["model"],
                    json.dumps(settings, ensure_ascii=False),
                    json.dumps(result, ensure_ascii=False, allow_nan=False),
                ),
            )
            return cursor.lastrowid

    def list(self) -> list[dict]:
        with self._connection() as db:
            return [
                dict(row)
                for row in db.execute("SELECT id, path, created, model FROM jobs ORDER BY id DESC")
            ]

    def get(self, job_id: int) -> dict:
        with self._connection() as db:
            row = db.execute("SELECT path, settings, result FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                raise KeyError(job_id)
            return dict(
                path=row["path"], settings=json.loads(row["settings"]), result=json.loads(row["result"])
            )

    def update(self, job_id: int, segments: list):
        data = json.dumps(segments, ensure_ascii=False, allow_nan=False)
        with self._connection() as db:
            changed = db.execute(
                "UPDATE jobs SET result=json_set(result, '$.segments', json(?)) WHERE id=?",
                (data, job_id),
            ).rowcount
            if not changed:
                raise KeyError(job_id)

    def delete(self, job_id: int):
        with self._connection() as db:
            db.execute("DELETE FROM jobs WHERE id=?", (job_id,))
