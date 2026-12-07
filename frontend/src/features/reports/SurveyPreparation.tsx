import { useState } from "react";
import { Download, FileText, FileSpreadsheet, BookOpen } from "lucide-react";
import { download, ignored, message } from "../../api";
import { Button, Notice } from "../../components";
import type { Catalog, Experiment, SurveyProtocol } from "../../types";
import OfferFormPreview from "../OfferFormPreview";
import OnlineSurvey from "./OnlineSurvey";

export default function SurveyPreparation({
  record,
  catalog,
  onSync,
}: {
  record: Experiment;
  catalog: Catalog;
  onSync: (csv: string, protocol: SurveyProtocol) => Promise<void>;
}) {
  const [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [onlineOpen, setOnlineOpen] = useState(false);
  const variants = Object.entries(record.scenario.variants);
  const minimum = record.scenario.deposit_minimum_rub;
  const segments = Object.keys(record.scenario.population);
  const missing = variants.flatMap(([vid]) =>
    segments
      .filter((sid) => !record.report[vid]?.segments[sid]?.n)
      .map((sid) => `${sid}/${vid}`),
  );
  const covered = variants.length * segments.length - missing.length;
  const exportKit = async () => {
    setBusy(true);
    setError("");
    try {
      await download("/export", {
        record_id: record.id,
        kind: "survey-kit",
        format: "zip",
      });
    } catch (e) {
      if (!ignored(e)) setError(message(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <section
      className="survey-preparation"
      aria-label="Подготовка живого опроса"
    >
      <div className="survey-preparation-heading">
        <div>
          <h2>
            <span className="validation-step" aria-hidden="true">
              2
            </span>{" "}
            Подготовьте живой опрос
          </h2>
          <p>
            Готовые материалы по этому снимку: тот же вопрос и те же условия,
            без результатов симуляции для респондентов.{" "}
            {record.scenario.population.senior
              ? "У участников 60+ сначала спросите о цифровом навыке отдельным бланком. Затем назначьте вариант и покажите только его."
              : "Участнику покажите только назначенный бланк."}
          </p>
        </div>
        <Button kind="primary" disabled={busy || !covered} onClick={exportKit}>
          <Download size={17} />
          {busy ? "Готовим комплект…" : "Скачать комплект опроса"}
        </Button>
      </div>
      {covered > 0 && (
        <details
          className="online-survey-disclosure"
          onToggle={(event) => setOnlineOpen(event.currentTarget.open)}
        >
          <summary>Настроить онлайн-опрос по ссылке</summary>
          {onlineOpen && <OnlineSurvey record={record} onSync={onSync} />}
        </details>
      )}
      <ul className="survey-kit-files" aria-label="Файлы в комплекте ZIP">
        <li>
          <FileText size={21} />
          <div>
            <strong>Бланки по вариантам</strong>
            <span>
              {record.scenario.population.senior
                ? "HTML для каждого предложения и отдельный вопрос о цифровом навыке"
                : "Отдельный HTML для каждого предложения"}
            </span>
          </div>
        </li>
        <li>
          <FileSpreadsheet size={21} />
          <div>
            <strong>Шаблон ответов</strong>
            <span>
              {record.scenario.population.senior
                ? "CSV с пустыми ответами и полем цифрового навыка"
                : "CSV с пустыми решениями"}
            </span>
          </div>
        </li>
        <li>
          <BookOpen size={21} />
          <div>
            <strong>План и инструкция для команды</strong>
            <span>
              Что согласовать до набора: критерий решения, выборка и сроки
            </span>
          </div>
        </li>
      </ul>
      {!covered ? (
        <Notice>
          Нет валидных ответов симуляции для сопоставления. Повторите
          исследование перед подготовкой проверки.
        </Notice>
      ) : missing.length > 0 ? (
        <Notice>
          Для {missing.length} пар «вариант — сегмент» нет валидных ответов
          симуляции. Они исключены из шаблона. Для проверки всей аудитории
          повторите запуск с нужным покрытием.
        </Notice>
      ) : null}
      {error && <Notice kind="error">{error}</Notice>}
      <details className="survey-preview">
        <summary>Посмотреть анкету и коды сегментов</summary>
        <div className="survey-preview-content">
          <div className="survey-questionnaire">
            <p className="help">
              Назначайте варианты случайно. Каждый участник видит только один
              бланк. В CSV входит ответ «да» или «нет» на вопрос.
            </p>
            <OfferFormPreview
              key={record.id}
              offers={variants}
              question={record.scenario.question}
              minimum={minimum}
            />
          </div>
          <div className="survey-segment-key">
            <h3>Коды для исследователя</h3>
            <p className="help">
              Отнесите респондента к сегменту по заранее согласованным критериям
              набора.
            </p>
            <dl>
              {segments.map((sid) => (
                <div key={sid}>
                  <dt>{catalog.segments[sid]?.name ?? sid}</dt>
                  <dd>
                    <code>{sid}</code>
                  </dd>
                </div>
              ))}
            </dl>
            {missing.length > 0 && (
              <p className="help">Без сопоставления: {missing.join(", ")}</p>
            )}
          </div>
        </div>
      </details>
    </section>
  );
}
