"""Интерактивные опросы без ПДн и с интеграцией в существующую CSV-проверку."""

from __future__ import annotations

import copy
import csv
import io
import json
import re
import secrets
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from .auth import digest
from .population import SEGMENTS
from .scenarios import deposit_terms
from .survey_materials import comparable_cells
from .validate import DIGITAL_SKILLS

RESPONDENT_COOKIE = "dvoinik_respondent"
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43}")
MAX_PARTICIPANTS = 10_000


def respondent_cookie(public_token):
    """Отдельная cookie для каждого опроса в одном браузере."""
    return RESPONDENT_COOKIE + "_" + digest(public_token)[:16]


def _timestamp(value=None):
    moment = (
        datetime.now(ZoneInfo("Europe/Moscow"))
        if value is None
        else datetime.fromtimestamp(value, ZoneInfo("Europe/Moscow"))
    )
    return moment.isoformat(timespec="seconds")


def _token(value, label="Ссылка"):
    if not isinstance(value, str) or not TOKEN_RE.fullmatch(value):
        raise ValueError(f"{label} недействительна. Запросите новую ссылку у исследователя.")
    return value


def _scenario(record):
    scenario = record["scenario"]
    population = {key: value for key, value in scenario["population"].items() if value > 0}
    return {
        "title": scenario["title"],
        "question": scenario["question"],
        "variants": copy.deepcopy(scenario["variants"]),
        "population": population,
        "segment_names": {key: SEGMENTS.get(key, {}).get("name", key) for key in population},
        **(
            {"deposit_minimum_rub": scenario["deposit_minimum_rub"]}
            if "deposit_minimum_rub" in scenario
            else {}
        ),
    }


def _participant(row, scenario):
    if row is None:
        return None
    result = {
        "status": "completed" if row["decision"] is not None else "assigned",
        "segment": row["segment"],
        "digital_skill": row["digital_skill"],
    }
    if row["decision"] is not None:
        result["decision"] = row["decision"]
    if row["status"] == "open" or row["decision"] is not None:
        variant = row["variant"]
        result.update(
            variant=variant,
            text=scenario["variants"][variant],
            question=scenario["question"],
            terms=deposit_terms(scenario),
        )
    return result


class LiveSurveyStore:
    """Владелец видит ссылки и метрики; публичный маршрут — только назначенный оффер."""

    def __init__(self, auth):
        self.auth = auth

    @staticmethod
    def _survey(row):
        scenario = json.loads(row["scenario_json"])
        return row, scenario

    def create(self, session_token, record, recruitment):
        principal = self.auth.resolve(session_token)
        if not comparable_cells(record):
            raise ValueError("Нет валидных ответов симуляции для сопоставления. Повторите исследование.")
        if not isinstance(recruitment, str) or not 3 <= len(recruitment.strip()) <= 1000:
            raise ValueError("Опишите способ набора участников: от 3 до 1000 символов.")
        recruitment.encode("utf-8")
        scenario = _scenario(record)
        with self.auth.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT * FROM live_surveys WHERE owner_id = ? AND record_id = ? ORDER BY created_at DESC LIMIT 1",
                (principal.id, record["id"]),
            ).fetchone()
            if existing:
                return self._owner_payload(db, existing)
            survey_id = uuid.uuid4().hex
            public_token = secrets.token_urlsafe(32)
            db.execute(
                "INSERT INTO live_surveys VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?)",
                (
                    survey_id,
                    principal.id,
                    record["id"],
                    public_token,
                    scenario["title"],
                    json.dumps(scenario, ensure_ascii=False, separators=(",", ":")),
                    recruitment.strip(),
                    self.auth.clock(),
                ),
            )
        return next(item for item in self.owner_list(session_token, record["id"]) if item["id"] == survey_id)

    def owner_list(self, session_token, record_id):
        principal = self.auth.resolve(session_token)
        with self.auth.connection() as db:
            rows = db.execute(
                "SELECT * FROM live_surveys WHERE owner_id = ? AND record_id = ? ORDER BY created_at DESC",
                (principal.id, record_id),
            ).fetchall()
            return [self._owner_payload(db, row) for row in rows]

    def _owner_payload(self, db, row):
        stats = db.execute(
            "SELECT count(*) AS started, sum(CASE WHEN decision IS NOT NULL THEN 1 ELSE 0 END) AS answered "
            "FROM survey_participants WHERE survey_id = ?",
            (row["id"],),
        ).fetchone()
        variants = {
            key: {"started": 0, "answered": 0} for key in json.loads(row["scenario_json"])["variants"]
        }
        for item in db.execute(
            "SELECT variant, count(*) AS started, sum(CASE WHEN decision IS NOT NULL THEN 1 ELSE 0 END) AS answered "
            "FROM survey_participants WHERE survey_id = ? GROUP BY variant",
            (row["id"],),
        ):
            variants[item["variant"]] = {"started": item["started"], "answered": item["answered"] or 0}
        return {
            "id": row["id"],
            "record_id": row["record_id"],
            "title": row["title"],
            "status": row["status"],
            "url": "/#/survey/" + row["token"],
            "created_at": _timestamp(row["created_at"]),
            "recruitment": row["recruitment"],
            "started": stats["started"],
            "answered": stats["answered"] or 0,
            "variants": variants,
        }

    def set_status(self, session_token, record_id, survey_id, active):
        principal = self.auth.resolve(session_token)
        status = "open" if active else "closed"
        with self.auth.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM live_surveys WHERE id = ? AND owner_id = ? AND record_id = ?",
                (survey_id, principal.id, record_id),
            ).fetchone()
            if row is None:
                raise ValueError("Опрос не найден в этом рабочем пространстве.")
            db.execute("UPDATE live_surveys SET status = ? WHERE id = ?", (status, survey_id))
            return self._owner_payload(db, {**dict(row), "status": status})

    def _public(self, db, token):
        row = db.execute("SELECT * FROM live_surveys WHERE token = ?", (_token(token),)).fetchone()
        if row is None:
            raise ValueError("Опрос не найден или ссылка недействительна.")
        return self._survey(row)

    @staticmethod
    def _current(db, survey_id, respondent_token):
        if not respondent_token:
            return None
        _token(respondent_token, "Сессия участника")
        return db.execute(
            "SELECT p.*, s.status FROM survey_participants p JOIN live_surveys s ON s.id = p.survey_id "
            "WHERE p.survey_id = ? AND p.token_hash = ?",
            (survey_id, digest(respondent_token)),
        ).fetchone()

    def public(self, token, respondent_token=None):
        with self.auth.connection() as db:
            row, scenario = self._public(db, token)
            participant = self._current(db, row["id"], respondent_token)
            return {
                "title": scenario["title"],
                "status": row["status"],
                "segments": [
                    {"id": key, "name": scenario["segment_names"][key]} for key in scenario["population"]
                ],
                "ask_digital_skill": "senior" in scenario["population"],
                "digital_skills": [{"id": key, "name": value} for key, value in DIGITAL_SKILLS.items()],
                "participant": _participant(participant, scenario),
            }

    def start(self, token, respondent_token, segment, digital_skill):
        with self.auth.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row, scenario = self._public(db, token)
            existing = self._current(db, row["id"], respondent_token)
            if existing is not None:
                if row["status"] != "open" and existing["decision"] is None:
                    raise ValueError("Опрос закрыт. Ответ по этой ссылке больше не принимается.")
                return _participant(existing, scenario), None
            if row["status"] != "open":
                raise ValueError("Опрос закрыт. Ответ по этой ссылке больше не принимается.")
            if segment not in scenario["population"]:
                raise ValueError("Выберите группу, к которой относитесь по критериям исследования.")
            if segment == "senior":
                if digital_skill is not None and digital_skill not in DIGITAL_SKILLS:
                    raise ValueError("Выберите вариант ответа о мобильном банке или пропустите вопрос.")
            elif digital_skill is not None:
                raise ValueError("Вопрос о цифровом навыке относится только к группе 60+.")
            count = db.execute(
                "SELECT count(*) FROM survey_participants WHERE survey_id = ?", (row["id"],)
            ).fetchone()[0]
            if count >= MAX_PARTICIPANTS:
                raise ValueError("Достигнут лимит участников. Исследователю нужно закрыть этот опрос.")
            participant_token = secrets.token_urlsafe(32)
            variant = secrets.choice(list(scenario["variants"]))
            db.execute(
                "INSERT INTO survey_participants VALUES (?, ?, ?, ?, ?, NULL, ?, NULL)",
                (row["id"], digest(participant_token), segment, digital_skill, variant, self.auth.clock()),
            )
            created = self._current(db, row["id"], participant_token)
            return _participant(created, scenario), participant_token

    def answer(self, token, respondent_token, decision):
        if decision not in {0, 1} or isinstance(decision, bool):
            raise ValueError("Выберите ответ «Да» или «Нет».")
        with self.auth.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row, scenario = self._public(db, token)
            participant = self._current(db, row["id"], respondent_token)
            if participant is None:
                raise ValueError(
                    "Сессия участника не найдена. Откройте ссылку и снова ответьте на первый вопрос."
                )
            if participant["decision"] is not None:
                return _participant(participant, scenario)
            if row["status"] != "open":
                raise ValueError("Опрос закрыт. Ответ по этой ссылке больше не принимается.")
            db.execute(
                "UPDATE survey_participants SET decision = ?, answered_at = ? WHERE token_hash = ? AND decision IS NULL",
                (decision, self.auth.clock(), digest(respondent_token)),
            )
            saved = self._current(db, row["id"], respondent_token)
            return _participant(saved, scenario)

    def sync(self, session_token, record_id, survey_id):
        principal = self.auth.resolve(session_token)
        with self.auth.connection() as db:
            row = db.execute(
                "SELECT * FROM live_surveys WHERE id = ? AND owner_id = ? AND record_id = ?",
                (survey_id, principal.id, record_id),
            ).fetchone()
            if row is None:
                raise ValueError("Опрос не найден в этом рабочем пространстве.")
            _, scenario = self._survey(row)
            answers = db.execute(
                "SELECT segment, variant, decision, digital_skill, answered_at FROM survey_participants "
                "WHERE survey_id = ? AND decision IS NOT NULL ORDER BY answered_at, token_hash",
                (survey_id,),
            ).fetchall()
            if not answers:
                raise ValueError("Пока нет завершённых ответов для сопоставления.")
            stream = io.StringIO(newline="")
            senior = "senior" in scenario["population"]
            fields = ["segment", "variant", "decision", *(["digital_skill"] if senior else [])]
            writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            for answer in answers:
                writer.writerow({key: answer[key] if answer[key] is not None else "" for key in fields})
            dates = [
                datetime.fromtimestamp(value, ZoneInfo("Europe/Moscow")).date().isoformat()
                for value in (row["created_at"], max(item["answered_at"] for item in answers))
            ]
            protocol = {
                "response_source": "human_reported",
                "assignment": "random_one",
                "recruitment": row["recruitment"],
                "collected_from": dates[0],
                "collected_to": dates[1],
                **({"skill_timing": "before_assignment"} if senior else {}),
            }
            return {
                "survey_id": survey_id,
                "csv": stream.getvalue(),
                "protocol": protocol,
                "answered": len(answers),
            }
