"""Transactional local history. Connections never cross Qt thread boundaries."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from datetime import date
from pathlib import Path

from src.core import DATA, LEGACY


class History:
    def __init__(self, database: Path | None = None):
        self.database = database or DATA / "database" / "history.sqlite3"
        self.database.parent.mkdir(parents=True, exist_ok=True)
        if database is None and not self.database.exists():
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

            if "state" not in {r[1] for r in db.execute("PRAGMA table_info(jobs)")}:
                db.execute("ALTER TABLE jobs ADD COLUMN state TEXT NOT NULL DEFAULT 'done'")
            db.execute("""CREATE TABLE IF NOT EXISTS segments (
                job INTEGER REFERENCES jobs(id) ON DELETE CASCADE, pos INTEGER, payload TEXT NOT NULL,
                PRIMARY KEY(job,pos)) WITHOUT ROWID""")
        if database is None:
            try:
                self.daily_backup()
            except (OSError, sqlite3.Error):
                logging.exception("History backup failed")

    @contextmanager
    def _connection(self):
        with closing(sqlite3.connect(self.database, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            yield db

    def backup(self, destination):
        destination = Path(destination)
        if destination.resolve() == self.database.resolve():
            raise ValueError("Выберите другой файл")
        destination.parent.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=destination.parent) as folder:
            tmp = Path(folder) / "snapshot.sqlite3"
            with self._connection() as source, closing(sqlite3.connect(tmp)) as dest:
                source.backup(dest)
            os.replace(tmp, destination)

    def daily_backup(self):
        folder = self.database.parent / "backups"
        path = folder / f"history-{date.today()}.sqlite3"
        if path.exists() or not self.list(limit=1):
            return
        self.backup(path)
        for old in sorted(folder.glob("history-????-??-??.sqlite3"))[:-7]:
            old.unlink()

    @staticmethod
    def _rows(db, key, rows):
        db.executemany(
            "INSERT OR REPLACE INTO segments(job,pos,payload) VALUES (?,?,?)",
            ((key, i, encode(segment)) for i, segment in rows),
        )

    def save(self, path, settings, result, *, state="done", key=None, start=0):
        meta = dict(result)
        segments = meta.pop("segments")
        with self._connection() as db:
            if key is None:
                key = db.execute(
                    "INSERT INTO jobs(path,model,settings,result,state) VALUES (?,?,?,?,?)",
                    (str(path), settings["model"], encode(settings), encode(meta), state),
                ).lastrowid
            else:
                if not db.execute(
                    "UPDATE jobs SET result=?,state=? WHERE id=?", (encode(meta), state, key)
                ).rowcount:
                    raise KeyError(key)
                db.execute("DELETE FROM segments WHERE job=? AND pos>=?", (key, start))
            self._rows(db, key, enumerate(segments[start:], start))
            return key

    def list(self, limit=-1, offset=0):
        with self._connection() as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT id,path,created,model,state FROM jobs ORDER BY id DESC LIMIT ? OFFSET ?",
                    (limit, offset),
                )
            ]

    def incomplete(self, key):
        with self._connection() as db:
            return (
                db.execute("SELECT 1 FROM jobs WHERE id=? AND state!='done'", (key,)).fetchone()
                is not None
            )

    def get(self, job_id):
        with self._connection() as db:
            db.execute("BEGIN")
            row = db.execute("SELECT path,settings,result FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                raise KeyError(job_id)
            result = json.loads(row["result"])
            if "segments" not in result:
                result["segments"] = [
                    json.loads(r[0])
                    for r in db.execute(
                        "SELECT payload FROM segments WHERE job=? ORDER BY pos", (job_id,)
                    )
                ]
            return dict(path=row["path"], settings=json.loads(row["settings"]), result=result)

    def update(self, job_id, segments, changed=None):
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT result FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                raise KeyError(job_id)
            meta = json.loads(row[0])
            if "segments" in meta:
                del meta["segments"]
                db.execute("UPDATE jobs SET result=? WHERE id=?", (encode(meta), job_id))
                changed = None
            if changed is None:
                db.execute("DELETE FROM segments WHERE job=?", (job_id,))
                self._rows(db, job_id, enumerate(segments))
            else:
                self._rows(db, job_id, ((i, segments[i]) for i in changed))

    def delete(self, job_id: int):
        with self._connection() as db:
            db.execute("DELETE FROM jobs WHERE id=?", (job_id,))


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
