"""Per-app research services over existing auth, jobs and domain modules."""

from __future__ import annotations

import copy
import csv
import io
import os
import threading
import uuid
from collections import OrderedDict

from fastapi import HTTPException, Request

from ..audiences import AudienceStore
from ..auth import AuthStore, digest
from ..comparison import compare_runs
from ..experiments import MAX_IMPORT_BYTES, attach_validation
from ..jobs import Jobs
from ..oidc import OIDCClient, OIDCConfig
from ..reporting import export_csv, export_json
from ..run_recovery import RunRecoveryStore
from ..runs import RunSettings, run_experiment
from ..scenarios import SCENARIOS
from ..storage import StorageError
from ..summary import team_summary
from ..survey_materials import survey_kit, survey_template
from ..surveys import LiveSurveyStore
from ..validate import load_survey


class SessionSnapshots:
    """Bounded ephemeral samples/previews, scoped by the session digest."""

    def __init__(self):
        self.lock = threading.RLock()
        self.sessions = OrderedDict()

    def state(self, token):
        key = digest(token)
        with self.lock:
            if key not in self.sessions:
                self.sessions[key] = {"samples": {}, "previews": OrderedDict()}
            self.sessions.move_to_end(key)
            while len(self.sessions) > 128:
                self.sessions.popitem(last=False)
            return self.sessions[key]

    def forget(self, token):
        with self.lock:
            self.sessions.pop(digest(token), None)


class Runtime:
    """Own every mutable service/cache for one factory invocation."""

    def __init__(self, path, mode, *, persist_runs=False):
        self.mode = mode
        public_demo = os.getenv("DVOINIK_PUBLIC_DEMO", "0")
        if public_demo not in {"0", "1"}:
            raise ValueError("DVOINIK_PUBLIC_DEMO принимает 0 или 1.")
        self.public_demo = public_demo == "1"
        persist_runs = persist_runs and mode == "local"
        self.auth = AuthStore(path, allow_demo=mode == "demo" or self.public_demo, persist_runs=persist_runs)
        journal = RunRecoveryStore(self.auth) if persist_runs else None
        self.jobs = Jobs(self.auth, deploy_lock=os.getenv("DVOINIK_DEPLOY_LOCK"), journal=journal)
        self.surveys = LiveSurveyStore(self.auth)
        self.audiences = AudienceStore(self.auth)
        oidc_config = OIDCConfig.from_env() if mode == "local" else None
        self.oidc = OIDCClient(oidc_config) if oidc_config else None
        self.snapshots = SessionSnapshots()

    def accessible(self, token, record_id):
        self.auth.resolve(token)
        cached_sample = None
        with self.snapshots.lock:
            samples = self.snapshots.state(token)["samples"]
            for record in samples.values():
                if record["id"] == record_id:
                    cached_sample = copy.deepcopy(record)
                    break
        pending = self.jobs.record(token, record_id, pending_only=True)
        if pending is not None:
            return pending
        try:
            return self.auth.workspace(token).get_record(record_id)
        except StorageError as exc:
            if str(exc) == "Эксперимент недоступен в этом рабочем пространстве.":
                if cached_sample is not None:
                    return cached_sample
                pending = self.jobs.record(token, record_id)
                if pending is not None:
                    return pending
                raise HTTPException(404, str(exc)) from exc
            raise

    def owned(self, token, record_id):
        record = self.accessible(token, record_id)
        if record.get("access") == "read":
            raise HTTPException(403, "Доступ только для чтения и экспорта.")
        return record

    @staticmethod
    def checked_text(value, label):
        try:
            size = len(value.encode("utf-8"))
        except UnicodeError as exc:
            raise ValueError(f"{label}: требуется корректный UTF-8.") from exc
        if size > MAX_IMPORT_BYTES:
            raise ValueError(f"{label}: максимальный размер — 5 МБ.")
        return value.lstrip("\ufeff")

    def checked_validation(self, token, record_id, content, protocol=None):
        record = self.accessible(token, record_id)
        preview = attach_validation(
            record, load_survey(io.StringIO(self.checked_text(content, "CSV"))), protocol=protocol
        )
        self.auth.resolve(token)
        return {"record": preview, "base_validation": copy.deepcopy(record.get("validation"))}

    def sample(self, token, key):
        if key not in SCENARIOS:
            raise HTTPException(404, "Шаблон исследования не найден.")
        with self.snapshots.lock:
            samples = self.snapshots.state(token)["samples"]
            if key not in samples:
                store = self.auth.workspace(token)
                record = run_experiment(key, SCENARIOS[key], RunSettings(), guard=store.guard)
                record["sample"] = True
                store.guard()
                samples[key] = record
            return copy.deepcopy(samples[key])

    def survey_preview(self, token, record_id, content, protocol=None):
        result = self.checked_validation(token, record_id, content, protocol)
        preview_id = uuid.uuid4().hex
        with self.snapshots.lock:
            previews = self.snapshots.state(token)["previews"]
            previews[preview_id] = copy.deepcopy(result["record"])
            while len(previews) > 128:
                previews.popitem(last=False)
        return {"preview_id": preview_id, **result}

    def cached_preview(self, token, record_id, preview_id):
        if preview_id is None:
            raise ValueError("Укажите идентификатор предпросмотра опроса.")
        with self.snapshots.lock:
            preview = self.snapshots.state(token)["previews"].get(preview_id)
            if preview is None:
                raise ValueError("Предпросмотр недоступен или устарел. Подготовьте его заново.")
            if preview["id"] != record_id:
                raise ValueError("Предпросмотр относится к другому исследованию.")
            return copy.deepcopy(preview)

    def save_validation(self, token, record_id, content, base_validation, protocol=None):
        self.owned(token, record_id)
        preview = self.checked_validation(token, record_id, content, protocol)["record"]
        record = self.auth.workspace(token).save(preview, expected_validation=base_validation)
        self.jobs.reconcile_saved(token, record)
        with self.snapshots.lock:
            samples = self.snapshots.state(token)["samples"]
            for key, sample in samples.items():
                if sample["id"] == record_id:
                    samples[key] = record
        return record

    def issue(self, token, record, options):
        record = {key: value for key, value in record.items() if key != "access"}
        formats = {
            "record": {"json", "csv"},
            "validation": {"json", "csv"},
            "survey-template": {"csv"},
            "survey-kit": {"zip"},
            "summary": {"html"},
            "preview": {"json"},
        }
        if options.format not in formats.get(options.kind, set()):
            raise ValueError(
                "Выберите JSON/CSV для отчёта или проверки, CSV для шаблона, "
                "ZIP для комплекта опроса, HTML для резюме или JSON для предпросмотра."
            )
        if options.kind == "preview":
            if options.format != "json":
                raise ValueError("Предпросмотр проверки доступен в JSON.")
            data = export_json(self.cached_preview(token, record["id"], options.preview_id))
        elif options.kind == "record":
            data = export_json(record) if options.format == "json" else export_csv(record)
        elif options.kind == "survey-template":
            data = survey_template(record)
        elif options.kind == "survey-kit":
            data = survey_kit(record)
        elif options.kind == "summary":
            data = team_summary(record)
        else:
            validation_record = (
                self.cached_preview(token, record["id"], options.preview_id)
                if options.preview_id is not None
                else record
            )
            validation = validation_record.get("validation")
            if validation is None:
                raise ValueError("Сначала загрузите опрос.")
            result = validation["result"]
            if options.format == "json":
                metadata = {
                    key: validation[key] for key in ("protocol", "digital_skill_timing") if key in validation
                }
                data = export_json({**result, **metadata})
            else:
                stream = io.StringIO()
                writer = csv.DictWriter(
                    stream, fieldnames=["variant", "segment", "survey_n", "actual", "predicted", "error"]
                )
                writer.writeheader()
                writer.writerows(result["cells"])
                data = stream.getvalue()
        handle = self.auth.issue_export(
            token,
            data,
            {
                "json": "application/json",
                "csv": "text/csv",
                "zip": "application/zip",
                "html": "text/html",
            }[options.format],
            f"dvoinik-{record['id']}-{options.kind}.{options.format}",
        )
        return {"url": f"/download/{handle}"}

    def comparison(self, token, body):
        left, right = self.accessible(token, body.left_id), self.accessible(token, body.right_id)
        result = {"left": left, "right": right, "comparison": compare_runs(left, right)}
        self.auth.resolve(token)
        return result


def get_runtime(request: Request) -> Runtime:
    return request.app.state.runtime
