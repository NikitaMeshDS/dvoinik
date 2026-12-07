import { useRef } from "react";
import {
  ArrowRight,
  FileText,
  FileJson,
  FileSpreadsheet,
  GitCompare,
} from "lucide-react";
import {
  Back,
  Heading,
  Button,
  Menu,
  Notice,
  date,
  decimal,
  percent,
} from "../../components";
import { nextStep } from "./nextStep";
import { surveySourceLabel } from "./surveySource";
import ResearchBrief from "./ResearchBrief";
import type { Experiment } from "../../types";
import type { Insights, ExportAction } from "./types";
export default function ReportHeader({
  record,
  base,
  analyticsError = "",
  onBack,
  onReuse,
  onCompare,
  onValidation,
  pending,
  onRetry,
  onExport: exportFile,
  readOnly = false,
}: {
  record: Experiment;
  base: Insights | null;
  analyticsError?: string;
  onBack: () => void;
  onReuse: () => void;
  onCompare: () => void;
  onValidation?: () => void;
  pending?: string;
  onRetry?: () => void;
  onExport: ExportAction;
  readOnly?: boolean;
}) {
  const variants = Object.keys(record.report),
    segments = Object.keys(record.scenario.population);
  const corrected = Object.entries(record.report).filter(
    ([, result]) => (result.inconsistent_n ?? 0) > 0,
  );
  const corrections = useRef<HTMLElement>(null);
  const ready = nextStep(record);
  const correctedOnly = ready.action === "review";
  const correctedCount = corrected.reduce(
    (total, [, row]) => total + (row.inconsistent_n ?? 0),
    0,
  );
  const hasQualityIssue = ready.action === "reuse" || correctedOnly;
  const summary = hasQualityIssue ? undefined : base?.summary;
  const next = pending ? nextStep(record, pending) : ready;
  const nextAction = readOnly
    ? (onValidation ?? (() => exportFile("html", "summary")))
    : next.action === "save"
      ? (onRetry ?? (() => exportFile("json")))
      : next.action === "reuse"
        ? onReuse
        : next.action === "review"
          ? () => corrections.current?.focus()
          : (onValidation ?? onReuse);
  return (
    <>
      <Back onClick={onBack} />
      <Heading
        title={record.scenario.title}
        description={
          record.sample ? "Демонстрационный пример" : date(record.created_at)
        }
        action={
          <div className="heading-actions">
            <Button kind="primary" onClick={nextAction}>
              {readOnly
                ? onValidation
                  ? "Открыть проверку опросом"
                  : "Скачать резюме"
                : next.action === "save" && !onRetry
                  ? "Скачать полный JSON"
                  : next.label}
              <ArrowRight size={18} aria-hidden="true" />
            </Button>
            <Menu label="Действия с отчётом">
              {!readOnly && (
                <button onClick={onReuse}>
                  <ArrowRight size={17} />
                  Следующая итерация
                </button>
              )}
              <button onClick={() => exportFile("html", "summary")}>
                <FileText size={17} />
                Резюме для команды
              </button>
              <button onClick={() => exportFile("json")}>
                <FileJson size={17} />
                Отчёт JSON
              </button>
              <button onClick={() => exportFile("csv")}>
                <FileSpreadsheet size={17} />
                Сегменты CSV
              </button>
              <button onClick={onCompare}>
                <GitCompare size={17} />
                Сравнить с исследованием
              </button>
            </Menu>
          </div>
        }
      />
      <ResearchBrief
        record={record}
        base={base}
        analyticsError={analyticsError}
        hasQualityIssue={hasQualityIssue}
        correctedCount={correctedOnly ? correctedCount : 0}
        next={next}
      />
      {pending && (
        <Notice kind="error">
          <strong>Результат пока не записан в архив.</strong> {pending}
          {onRetry && (
            <div className="inline-actions">
              <button className="text-link" onClick={() => exportFile("json")}>
                Скачать полный JSON
              </button>
            </div>
          )}
        </Notice>
      )}
      {corrected.length > 0 && (
        <section
          ref={corrections}
          tabIndex={-1}
          aria-label="Корректировки ответов"
        >
          <Notice kind="warning">
            <strong>Модель неоднозначно указала вероятность согласия.</strong>
            <p>
              Ответ «да/нет» расходился с вероятностью. При обработке таких
              ответов приложение заменило вероятность p на 1 − p. Итоговые
              показатели включают эту корректировку.
            </p>
            <ul aria-label="Корректировки вероятностей по вариантам">
              {corrected.map(([variant, result]) => (
                <li key={variant}>
                  Вариант {variant}: {result.inconsistent_n} из {result.n}{" "}
                  ответов
                  {result.n > 0
                    ? " (" + percent(result.inconsistent_n! / result.n) + ")"
                    : ""}
                  {result.raw_probability && result.probability
                    ? ` — Средняя вероятность по всем ${result.n} валидным ответам до корректировки: ${percent(result.raw_probability.mean)}; после: ${percent(result.probability.mean)}.`
                    : " — Исходные значения не сохранены; среднее до корректировки неизвестно."}
                </li>
              ))}
            </ul>
            <p>
              {correctedOnly
                ? "Сравните значения до и после корректировки. Если она могла повлиять на вывод, перепроверьте его перед выбором варианта."
                : "Проверьте формулировку запроса и повторите запуск с однозначным форматом ответа перед интерпретацией различий."}
            </p>
          </Notice>
        </section>
      )}
      {base && (
        <div className={"quality-note " + base.quality.kind}>
          <span />
          <div>
            <strong>{base.quality.title}</strong>
            <p>{base.quality.detail}</p>
          </div>
          <ul className="quality-checks" aria-label="Проверки качества">
            <li className={base.stability?.level ?? "muted"}>
              Лидер в повторных выборках:{" "}
              {base.stability
                ? decimal(base.stability.share * 100, 0) + "%"
                : "нужны два варианта"}
            </li>
            <li
              className={
                !base.baseline || base.baseline.error
                  ? "muted"
                  : base.baseline.same_leader
                    ? "stable"
                    : "moderate"
              }
            >
              Простой подход:{" "}
              {!base.baseline
                ? "нет в снимке"
                : base.baseline.error
                  ? "ошибка запроса"
                  : base.baseline.same_leader
                    ? "лидер совпадает"
                    : "лидеры различаются"}
            </li>
            <li className="muted">
              {record.validation
                ? surveySourceLabel(record.validation.protocol)
                : "Сравнение с опросом"}
              :{" "}
              {record.validation
                ? "ошибка " +
                  decimal(record.validation.result.mae_conversion * 100) +
                  " п.п."
                : "ещё не загружен"}
            </li>
          </ul>
        </div>
      )}
      <div className="report-summary">
        <div className="summary-main">
          <span>
            {summary?.leaders.length === 1
              ? "Лидер симуляции"
              : summary?.leaders.length
                ? "Равный результат"
                : "Доля согласий"}
          </span>
          <strong>
            {summary?.leaders.length ? percent(summary.best) : "—"}
          </strong>
          <small>
            {summary?.leaders.length
              ? "Вариант " + summary.leaders.join(" / ")
              : hasQualityIssue
                ? "Сначала проверьте качество"
                : summary
                  ? "Нет валидных ответов"
                  : analyticsError
                    ? "Аналитика недоступна"
                    : "Загружаем аналитику…"}{" "}
            · вся аудитория
          </small>
        </div>
        <div>
          <span>Двойников</span>
          <strong>{record.n.toLocaleString("ru-RU")}</strong>
          <small>Сегментов: {segments.length}</small>
        </div>
        <div>
          <span>Предложений</span>
          <strong>{variants.length}</strong>
          <small>
            {Object.values(record.report)
              .reduce((n, r) => n + r.n, 0)
              .toLocaleString("ru-RU")}{" "}
            валидных ответов
          </small>
        </div>
        <div>
          <span>Отрыв от следующего</span>
          <strong>
            {summary ? decimal(summary.gap_pp) : "—"} <small>п.п.</small>
          </strong>
          <small>Описательное сравнение</small>
        </div>
      </div>
      {!!base?.summary.failed_n && (
        <details className="disclosure error-details">
          <summary>
            {base.summary.failed_n} ошибок модели · проверить покрытие
          </summary>
          <div className="disclosure-content">
            {Object.entries(record.report).map(([vid, r]) => (
              <p key={vid}>
                Вариант {vid}: {r.n} / {r.requested_n} ответов.{" "}
                {(r.failure_examples ?? []).join(" ")}
              </p>
            ))}
          </div>
        </details>
      )}
    </>
  );
}
