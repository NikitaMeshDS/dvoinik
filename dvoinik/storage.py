"""Локальный архив одного рабочего пространства. SQLite не заменяет контроль доступа."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from .experiments import load_experiment
from .reporting import export_json


class StorageError(Exception):
    """Архив недоступен или содержит несовместимые данные."""


class StorageConflict(StorageError):
    """Другая сессия уже обновила проверку опросом."""


KEEP_VALIDATION = object()


class ExperimentStore:
    def __init__(self, path, *, owner_id=None, guard=None, persist_runs=False):
        self.path = Path(path)
        self.owner_id = owner_id
        self.guard = guard or (lambda: None)
        self.persist_runs = persist_runs

    @contextmanager
    def _connection(self):
        connection = None
        try:
            self.guard()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.path, timeout=5)
            with connection:
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS experiments (id TEXT PRIMARY KEY, created_at REAL NOT NULL, payload TEXT NOT NULL, owner_id TEXT)"
                )
                columns = {row[1] for row in connection.execute("PRAGMA table_info(experiments)")}
                if "owner_id" not in columns:
                    backup_path = self.path.with_name(
                        f"{self.path.stem}.pre-auth-{uuid.uuid4().hex[:8]}.sqlite3"
                    )
                    with sqlite3.connect(backup_path) as backup:
                        connection.backup(backup)
                    backup_path.chmod(0o600)
                    connection.execute("BEGIN IMMEDIATE")
                    columns = {row[1] for row in connection.execute("PRAGMA table_info(experiments)")}
                    if "owner_id" not in columns:
                        connection.execute("ALTER TABLE experiments ADD COLUMN owner_id TEXT")
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS experiments_owner ON experiments(owner_id, created_at)"
                )
                connection.commit()
                yield connection
        except (sqlite3.Error, OSError) as exc:
            raise StorageError(
                "Локальный архив недоступен. Проверьте путь и права записи на сервере."
            ) from exc
        finally:
            if connection is not None:
                connection.close()

    def list_records(self):
        with self._connection() as connection:
            tables = {
                row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            }
            shared = {"experiment_shares", "users"} <= tables
            rows = connection.execute(
                "SELECT e.payload, e.owner_id IS ? AS owned FROM experiments e "
                "WHERE e.owner_id IS ? OR "
                + (
                    "EXISTS (SELECT 1 FROM experiment_shares s JOIN users u ON u.id = s.user_id "
                    "WHERE s.record_id = e.id AND s.owner_id = e.owner_id AND s.user_id IS ? AND u.active = 1)"
                    if shared
                    else "0"
                )
                + " ORDER BY e.created_at, e.id",
                (self.owner_id, self.owner_id, *([self.owner_id] if shared else [])),
            ).fetchall()
        try:
            records = []
            for row in rows:
                record = load_experiment(row[0])
                if not row[1]:
                    record["access"] = "read"
                records.append(record)
            return records
        except ValueError as exc:
            raise StorageError("В локальном архиве есть повреждённый отчёт. Файл архива сохранён.") from exc

    def save(self, record, *, expected_validation=KEEP_VALIDATION):
        # Одинаковая проверка для импорта, сохранения и повторного чтения.
        checked = load_experiment(export_json(record))
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self.guard()
            row = connection.execute(
                "SELECT payload, owner_id FROM experiments WHERE id = ?", (checked["id"],)
            ).fetchone()
            if row:
                if row[1] != self.owner_id:
                    raise StorageError("Эксперимент недоступен в этом рабочем пространстве.")
                original = load_experiment(row[0])
                before = {k: v for k, v in original.items() if k != "validation"}
                after = {k: v for k, v in checked.items() if k != "validation"}
                if before != after:
                    raise StorageError("Этот ID уже принадлежит другому снимку эксперимента.")
                saved = original.get("validation")
                if expected_validation is KEEP_VALIDATION:
                    if saved:
                        checked["validation"] = saved
                    else:
                        checked.pop("validation", None)
                elif saved != expected_validation:
                    raise StorageConflict(
                        "Проверка опросом уже изменена в другой сессии. "
                        "Скачайте текущий JSON и откройте новую сессию перед повторным сохранением."
                    )
            connection.execute(
                "INSERT INTO experiments (id, created_at, payload, owner_id) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET payload = excluded.payload",
                (
                    checked["id"],
                    datetime.fromisoformat(checked["created_at"]).timestamp(),
                    json.dumps(checked, ensure_ascii=False, allow_nan=False),
                    self.owner_id,
                ),
            )
            if self.persist_runs:
                connection.execute(
                    "DELETE FROM research_jobs WHERE id = ? AND owner_id = ?",
                    (checked["id"], self.owner_id),
                )
        return checked

    def get_record(self, record_id):
        with self._connection() as connection:
            tables = {
                row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            }
            shared = {"experiment_shares", "users"} <= tables
            row = connection.execute(
                "SELECT e.payload, e.owner_id IS ? AS owned FROM experiments e "
                "WHERE e.id = ? AND (e.owner_id IS ? OR ("
                + (
                    "EXISTS (SELECT 1 FROM experiment_shares s JOIN users u ON u.id = s.user_id "
                    "WHERE s.record_id = e.id AND s.owner_id = e.owner_id AND s.user_id IS ? AND u.active = 1)"
                    if shared
                    else "0"
                )
                + "))",
                (self.owner_id, record_id, self.owner_id, *([self.owner_id] if shared else [])),
            ).fetchone()
        if row is None:
            raise StorageError("Эксперимент недоступен в этом рабочем пространстве.")
        record = load_experiment(row[0])
        if not row[1]:
            record["access"] = "read"
        return record
