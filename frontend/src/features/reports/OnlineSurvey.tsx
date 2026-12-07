import { useEffect, useState, type FormEvent } from "react";
import { Clipboard, ExternalLink, RefreshCw } from "lucide-react";
import { api, ignored, message } from "../../api";
import { Button, Notice } from "../../components";
import type { Experiment, SurveyProtocol } from "../../types";

type LiveSurvey = {
  id: string;
  title: string;
  status: "open" | "closed";
  url: string;
  recruitment: string;
  started: number;
  answered: number;
  variants: Record<string, { started: number; answered: number }>;
};
type SyncPayload = {
  csv: string;
  protocol: SurveyProtocol;
  answered: number;
};

export default function OnlineSurvey({
  record,
  onSync,
}: {
  record: Experiment;
  onSync: (csv: string, protocol: SurveyProtocol) => Promise<void>;
}) {
  const [surveys, setSurveys] = useState<LiveSurvey[]>([]);
  const [recruitment, setRecruitment] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const load = async () => {
    try {
      const result = await api.request<{ surveys: LiveSurvey[] }>(
        "/experiments/" + record.id + "/surveys",
      );
      setSurveys(result.surveys);
      setError("");
    } catch (e) {
      if (!ignored(e)) setError(message(e));
    }
  };
  useEffect(() => {
    void load();
  }, [record.id]);
  const create = async (event: FormEvent) => {
    event.preventDefault();
    setBusy("create");
    setError("");
    setNotice("");
    try {
      await api.request("/experiments/" + record.id + "/surveys", "POST", {
        recruitment,
      });
      await load();
      setNotice("Ссылка создана. Условия зафиксированы по этому снимку.");
    } catch (e) {
      if (!ignored(e)) setError(message(e));
    } finally {
      setBusy("");
    }
  };
  const toggle = async (survey: LiveSurvey) => {
    setBusy(survey.id);
    setError("");
    try {
      await api.request(
        `/experiments/${record.id}/surveys/${survey.id}`,
        "PUT",
        { active: survey.status !== "open" },
      );
      await load();
    } catch (e) {
      if (!ignored(e)) setError(message(e));
    } finally {
      setBusy("");
    }
  };
  const sync = async (survey: LiveSurvey) => {
    setBusy("sync-" + survey.id);
    setError("");
    setNotice("");
    try {
      const payload = await api.request<SyncPayload>(
        `/experiments/${record.id}/surveys/${survey.id}/sync`,
        "POST",
      );
      await onSync(payload.csv, payload.protocol);
      setNotice(
        `${payload.answered} завершённых ответов переданы в предпросмотр. Проверьте метрики и сохраните проверку ниже.`,
      );
      await load();
    } catch (e) {
      if (!ignored(e)) setError(message(e));
    } finally {
      setBusy("");
    }
  };
  const copy = async (url: string) => {
    setError("");
    setNotice("");
    try {
      await navigator.clipboard.writeText(
        new URL(url, window.location.origin).href,
      );
      setNotice(
        "Ссылка скопирована. Передавайте её только участникам исследования.",
      );
    } catch {
      setError(
        "Не удалось скопировать автоматически. Выделите ссылку и скопируйте вручную.",
      );
    }
  };
  return (
    <div className="online-survey">
      <h3>Онлайн-опрос по ссылке</h3>
      <p className="help">
        Участник сначала выбирает сегмент, затем случайно получает один вариант.
        Имена, контакты и свободные комментарии не собираются. Один браузер —
        один ответ; личность и подлинность ответов сервис не проверяет.
      </p>
      {surveys.length === 0 && (
        <form className="online-survey-create" onSubmit={create}>
          <label className="field">
            <span>Как и кого планируете набирать</span>
            <textarea
              required
              minLength={3}
              maxLength={1000}
              value={recruitment}
              onChange={(event) => setRecruitment(event.target.value)}
              placeholder="Например: добровольный набор клиентов по заранее согласованным критериям"
            />
          </label>
          <Button kind="primary" type="submit" disabled={busy !== ""}>
            {busy === "create" ? "Создаём…" : "Создать ссылку на опрос"}
          </Button>
        </form>
      )}
      {surveys.map((survey) => (
        <article className="online-survey-card" key={survey.id}>
          <div className="online-survey-status" aria-live="polite">
            <strong>
              {survey.status === "open" ? "Идёт набор" : "Опрос закрыт"}
            </strong>
            <span>
              {survey.answered} завершённых · {survey.started} начали
            </span>
          </div>
          <div className="online-survey-answers">
            <strong>Ответы по вариантам</strong>
            <ul>
              {Object.entries(survey.variants).map(([variant, counts]) => (
                <li key={variant}>
                  <span>Вариант {variant}</span>
                  <span>
                    {counts.answered} завершённых · {counts.started} начали
                  </span>
                </li>
              ))}
            </ul>
          </div>
          <label className="field">
            <span>Ссылка для участников</span>
            <input
              readOnly
              value={new URL(survey.url, window.location.origin).href}
              onFocus={(e) => e.currentTarget.select()}
            />
          </label>
          <div className="inline-actions">
            <Button onClick={() => copy(survey.url)}>
              <Clipboard size={16} /> Копировать ссылку
            </Button>
            <a
              className="button"
              href={survey.url}
              target="_blank"
              rel="noreferrer"
            >
              <ExternalLink size={16} /> Открыть анкету
            </a>
            <Button disabled={busy !== ""} onClick={() => toggle(survey)}>
              {survey.status === "open" ? "Закрыть набор" : "Открыть снова"}
            </Button>
            <Button
              kind="primary"
              disabled={busy !== "" || survey.answered === 0}
              onClick={() => sync(survey)}
            >
              <RefreshCw size={16} />
              {busy === "sync-" + survey.id
                ? "Проверяем…"
                : "Сопоставить ответы"}
            </Button>
          </div>
          <p className="help online-survey-next">
            Чтобы увидеть ответы в результатах, нажмите «Сопоставить ответы».
            Метрики появятся ниже, в блоке «Сопоставьте ответы». Проверьте их и
            нажмите «Сохранить проверку» — только после этого сопоставление
            закрепится в отчёте.
          </p>
          <p className="help">Набор: {survey.recruitment}</p>
        </article>
      ))}
      {notice && <Notice>{notice}</Notice>}
      {error && <Notice kind="error">{error}</Notice>}
    </div>
  );
}
