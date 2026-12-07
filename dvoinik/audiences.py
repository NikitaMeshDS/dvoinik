"""Versioned researcher-defined mixes of the known, documented segments."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from .experiments import normalize_population


def _text(value, label, maximum, *, required=True):
    if not isinstance(value, str) or len(value.strip()) > maximum or (required and not value.strip()):
        requirement = "непустой " if required else ""
        raise ValueError(f"{label}: нужен {requirement}текст до {maximum} символов.")
    try:
        value.encode("utf-8")
    except UnicodeError as exc:
        raise ValueError(f"{label}: требуется корректный UTF-8.") from exc
    return value.strip()


class AudienceStore:
    """Presets are immutable versions; notes are researcher claims, not bank calibration."""

    def __init__(self, auth):
        self.auth = auth

    @staticmethod
    def _payload(row):
        return {
            "id": row["id"],
            "name": row["name"],
            "version": row["version"],
            "population": json.loads(row["population_json"]),
            "calibration_note": row["calibration_note"],
            "calibration_status": "researcher_note",
            "created_at": datetime.fromtimestamp(row["created_at"], ZoneInfo("Europe/Moscow")).isoformat(
                timespec="seconds"
            ),
        }

    def list(self, session_token):
        principal = self.auth.resolve(session_token)
        with self.auth.connection() as db:
            rows = db.execute(
                "SELECT * FROM audience_presets WHERE owner_id = ? ORDER BY name, version DESC",
                (principal.id,),
            ).fetchall()
            return [self._payload(row) for row in rows]

    def create(self, session_token, name, population, calibration_note):
        principal = self.auth.resolve(session_token)
        name = _text(name, "Название аудитории", 80)
        calibration_note = _text(calibration_note, "Примечание об основании аудитории", 1000, required=False)
        normalized = normalize_population(population)
        preset_id = uuid.uuid4().hex
        with self.auth.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            count = db.execute(
                "SELECT count(*) FROM audience_presets WHERE owner_id = ?", (principal.id,)
            ).fetchone()[0]
            if count >= 100:
                raise ValueError("Сохранено не более 100 версий аудиторий. Используйте существующие версии.")
            version = db.execute(
                "SELECT coalesce(max(version), 0) + 1 FROM audience_presets WHERE owner_id = ? AND name = ?",
                (principal.id, name),
            ).fetchone()[0]
            db.execute(
                "INSERT INTO audience_presets VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    preset_id,
                    principal.id,
                    name,
                    version,
                    json.dumps(normalized, ensure_ascii=False, allow_nan=False),
                    calibration_note,
                    self.auth.clock(),
                ),
            )
            row = db.execute("SELECT * FROM audience_presets WHERE id = ?", (preset_id,)).fetchone()
            return self._payload(row)
