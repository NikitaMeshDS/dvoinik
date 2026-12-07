import { useRef } from "react";
import {
  Plus,
  ArrowUpRight,
  Upload,
  GitCompare,
  ChevronLeft,
  ChevronRight,
  RefreshCw,
  FlaskConical,
  MessageSquare,
  Users,
  ClipboardCheck,
} from "lucide-react";
import { Button, Heading, Empty, Menu, Notice, date } from "./components";
import { type Experiment } from "./types";
import { chronological, plural } from "./data";
import ResponsePreview from "./features/research/ResponsePreview";
import ResearchFilters, {
  type ResearchFilterState,
} from "./features/research/ResearchFilters";
import { hypothesisVerdict } from "./features/reports/OriginBanner";
import { surveySourceLabel } from "./features/reports/surveySource";
function originTag(r: Experiment) {
  const origin = r.scenario.origin;
  if (!origin) return "";
  if (origin.kind === "iteration") return "Итерация";
  const verdict = hypothesisVerdict(r)?.kind;
  return (
    "Гипотеза «" +
    origin.lever +
    "»" +
    (verdict === "better"
      ? " · в симуляции выше B"
      : verdict === "worse"
        ? " · в симуляции выше A"
        : verdict === "same"
          ? " · оценки симуляции близки"
          : "")
  );
}

export type LibraryState = ResearchFilterState & {
  page: number;
  compare: boolean;
  selected: string[];
};
export const INITIAL_LIBRARY: LibraryState = {
  search: "",
  mode: "all",
  survey: "all",
  page: 0,
  filtersOpen: false,
  compare: false,
  selected: [],
};
export default function Library({
  records,
  state,
  onState,
  onNew,
  onOpen,
  onImport,
  onSample,
  onCompare,
  pending,
  loading = false,
  error = "",
  onReload,
  readOnly = false,
}: {
  records: Experiment[];
  state: LibraryState;
  onState: (s: LibraryState) => void;
  onNew: () => void;
  onOpen: (id: string, tab?: "validation") => void;
  onImport: () => void;
  onSample: () => void;
  onCompare: (ids: string[]) => void;
  pending: Set<string>;
  loading?: boolean;
  error?: string;
  onReload?: () => void;
  readOnly?: boolean;
}) {
  const searchRef = useRef<HTMLInputElement>(null);
  const patch = (p: Partial<LibraryState>) => onState({ ...state, ...p });
  const recordsById = new Map<string, Experiment>();
  const relatedCounts = new Map<string, number>();
  let llmCount = 0;
  let surveyCount = 0;
  for (const record of records) {
    recordsById.set(record.id, record);
    if (!record.mock) llmCount++;
    if (record.validation) surveyCount++;
    const sourceId = record.scenario.origin?.record_id;
    if (sourceId && sourceId !== record.id) {
      relatedCounts.set(sourceId, (relatedCounts.get(sourceId) ?? 0) + 1);
    }
  }
  const filtered = chronological(records).filter((r) => {
    const text = [
      r.scenario.title,
      r.scenario.question,
      ...Object.values(r.scenario.variants),
      r.model,
      r.id,
    ]
      .join(" ")
      .toLowerCase();
    return (
      text.includes(state.search.toLowerCase()) &&
      (state.mode === "all" || (state.mode === "demo") === r.mock) &&
      (state.survey === "all" || (state.survey === "yes") === !!r.validation)
    );
  });
  const pages = Math.max(1, Math.ceil(filtered.length / 8)),
    page = Math.min(state.page, pages - 1);
  const toggle = (id: string) =>
    patch({
      selected: state.selected.includes(id)
        ? state.selected.filter((v) => v !== id)
        : state.selected.length < 2
          ? [...state.selected, id]
          : state.selected,
    });
  return (
    <>
      <section className="library-intro" aria-label="Лаборатория исследований">
        <Heading
          title="Исследования"
          description={
            readOnly
              ? "Доступные исследования для чтения, сравнения и экспорта."
              : "Ваши гипотезы, ответы и следующие итерации — в одном месте."
          }
          action={
            <div className="heading-actions">
              {!readOnly && (
                <Button kind="primary" onClick={onNew}>
                  <Plus size={18} />
                  Новое исследование
                </Button>
              )}
              <Menu label="Действия с исследованиями">
                {!readOnly && (
                  <button onClick={onImport}>
                    <Upload size={17} />
                    Импорт JSON
                  </button>
                )}
                <button
                  disabled={records.length < 2}
                  onClick={() =>
                    patch({ compare: !state.compare, selected: [] })
                  }
                >
                  <GitCompare size={17} />
                  {state.compare ? "Завершить выбор" : "Сравнить исследования"}
                </button>
              </Menu>
            </div>
          }
        />
        <ol className="research-journey" aria-label="Путь исследования">
          <li>
            <MessageSquare size={19} aria-hidden="true" />
            <div>
              <strong>Сформулируйте</strong>
              <span>Вопрос и варианты предложения</span>
            </div>
          </li>
          <li>
            <Users size={19} aria-hidden="true" />
            <div>
              <strong>Исследуйте реакции</strong>
              <span>Синтетическая аудитория и барьеры</span>
            </div>
          </li>
          <li>
            <ClipboardCheck size={19} aria-hidden="true" />
            <div>
              <strong>Проверьте на людях</strong>
              <span>Живой опрос и сопоставление</span>
            </div>
          </li>
        </ol>
      </section>
      {error && (
        <Notice kind="error">
          {error}
          <div className="inline-actions">
            <Button onClick={onReload}>
              <RefreshCw size={16} />
              Повторить загрузку исследований
            </Button>
          </div>
        </Notice>
      )}
      {loading && records.length === 0 ? (
        <div
          className="archive-loading"
          role="status"
          aria-label="Загрузка исследований"
        >
          <p>Открываем ваши исследования…</p>
          <div />
          <div />
          <div />
        </div>
      ) : records.length === 0 && !error ? (
        <Empty
          title="Ваша лаборатория готова"
          action={
            <button className="text-link" onClick={onSample}>
              Посмотреть пример исследования
              <ArrowUpRight size={16} />
            </button>
          }
        >
          Выберите сценарий, сформулируйте предложения и узнайте, какие вопросы
          стоит задать живой аудитории.
        </Empty>
      ) : records.length > 0 ? (
        <>
          <section className="library-surface" aria-label="Архив исследований">
            <div className="library-overview">
              <div>
                <strong>{records.length}</strong>
                <span>
                  {plural(
                    records.length,
                    "исследование",
                    "исследования",
                    "исследований",
                  )}
                </span>
              </div>
              {llmCount > 0 && (
                <div>
                  <strong>{llmCount}</strong>
                  <span>
                    {plural(llmCount, "запуск", "запуска", "запусков")} LLM
                  </span>
                </div>
              )}
              <div className={surveyCount ? "has-survey" : "no-survey"}>
                {surveyCount > 0 ? (
                  <span>Исследований с загруженным опросом: {surveyCount}</span>
                ) : (
                  <span>Опросы ещё не загружены</span>
                )}
              </div>
            </div>
            <p className="library-survey-note help">
              Мини-графики показывают доли согласий в симуляции.
              {surveyCount > 0 &&
                " Загрузка опроса сама по себе не подтверждает гипотезу. Проверьте покрытие, состав выборки и протокол в отчёте."}
            </p>
            <ResearchFilters
              searchRef={searchRef}
              state={state}
              onChange={(changes) =>
                patch({
                  ...changes,
                  page: changes.filtersOpen === undefined ? 0 : state.page,
                })
              }
            />
            {loading && (
              <p className="refresh-status" role="status">
                Обновляем исследования…
              </p>
            )}
            {state.compare && (
              <div className="selection-bar">
                <span>
                  Выберите два исследования: {state.selected.length} / 2
                </span>
                <Button
                  kind="primary"
                  disabled={state.selected.length !== 2}
                  onClick={() => onCompare(state.selected)}
                >
                  <GitCompare size={17} />
                  Сравнить
                </Button>
                <button
                  className="text-link"
                  onClick={() => patch({ compare: false, selected: [] })}
                >
                  Отмена
                </button>
              </div>
            )}
            {filtered.length === 0 ? (
              <Empty
                title="Совпадений нет"
                action={
                  <Button
                    onClick={() => {
                      searchRef.current?.focus();
                      patch({
                        search: "",
                        mode: "all",
                        survey: "all",
                        page: 0,
                      });
                    }}
                  >
                    Сбросить поиск и фильтры
                  </Button>
                }
              >
                Измените запрос или фильтры, чтобы увидеть другие исследования.
              </Empty>
            ) : (
              <div className="study-list">
                <div className="study-list-head" aria-hidden="true">
                  <span>Исследование</span>
                  <span>Согласия в симуляции</span>
                  <span>Статус опроса</span>
                </div>
                {filtered.slice(page * 8, page * 8 + 8).map((r) => {
                  const hasAnswers = Object.values(r.report).some(
                    (v) => v.n > 0 && v.conversion !== null,
                  );
                  const rankingLimit = r.validation?.result.ranking_unavailable;
                  const status =
                    rankingLimit === "missing_variants"
                      ? "Не все предложения оценены"
                      : rankingLimit === "different_mix"
                        ? "Состав групп различается"
                        : r.validation
                          ? "Опрос загружен"
                          : r.mock
                            ? "Демонстрация"
                            : hasAnswers
                              ? "Только симуляция"
                              : "Нет валидных ответов";
                  const surveyAction = rankingLimit
                    ? "Проверить ограничения опроса"
                    : r.validation
                      ? "Посмотреть расхождения"
                      : r.mock
                        ? "Открыть пример проверки"
                        : "Подготовить опрос";
                  const origin = r.scenario.origin;
                  const source =
                    origin && origin.record_id !== r.id
                      ? recordsById.get(origin.record_id)
                      : undefined;
                  const relatedCount = relatedCounts.get(r.id) ?? 0;
                  return (
                    <div
                      className={"study-row" + (origin ? " study-child" : "")}
                      key={r.id}
                    >
                      {state.compare && (
                        <input
                          type="checkbox"
                          aria-label={
                            "Выбрать " +
                            r.scenario.title +
                            ", " +
                            date(r.created_at) +
                            ", " +
                            r.id
                          }
                          checked={state.selected.includes(r.id)}
                          disabled={
                            !state.selected.includes(r.id) &&
                            state.selected.length === 2
                          }
                          onChange={() => toggle(r.id)}
                        />
                      )}
                      <button
                        className="study-main"
                        onClick={() => onOpen(r.id)}
                      >
                        <span className="study-icon" aria-hidden="true">
                          <FlaskConical size={21} />
                        </span>
                        <span className="study-context">
                          <strong>{r.scenario.title}</strong>
                          <span className="study-question">
                            {r.scenario.question}
                          </span>
                          <span className="study-tags">
                            <i className={r.mock ? "demo" : "llm"}>
                              {r.mock ? "Демо" : "LLM"}
                            </i>
                            {r.scenario.origin && (
                              <i
                                className={
                                  "origin " +
                                  (hypothesisVerdict(r)?.kind ?? "iteration")
                                }
                                title={
                                  "Из исследования «" +
                                  r.scenario.origin.title +
                                  "»"
                                }
                              >
                                {originTag(r)}
                              </i>
                            )}
                            {pending.has(r.id) && (
                              <i className="warning">Ожидает записи</i>
                            )}
                          </span>
                          {r.validation && (
                            <small>
                              {surveySourceLabel(r.validation.protocol)}
                            </small>
                          )}
                        </span>
                        <ResponsePreview report={r.report} />
                        <span className="study-result">
                          <small>{status}</small>
                        </span>
                        <ArrowUpRight size={19} />
                      </button>
                      <div className="study-footer">
                        <div className="study-lineage">
                          {source ? (
                            <button
                              className="text-link study-source"
                              aria-label={
                                "Исходное исследование — " +
                                source.scenario.title
                              }
                              onClick={() => onOpen(source.id)}
                            >
                              <GitCompare size={15} aria-hidden="true" />
                              <span>Из «{source.scenario.title}»</span>
                            </button>
                          ) : origin ? (
                            <span className="study-source-unavailable">
                              Источник недоступен в архиве: «{origin.title}»
                            </span>
                          ) : relatedCount > 0 ? (
                            <span className="study-related-count">
                              <GitCompare size={15} aria-hidden="true" />
                              {relatedCount}{" "}
                              {plural(
                                relatedCount,
                                "связанный запуск",
                                "связанных запуска",
                                "связанных запусков",
                              )}
                            </span>
                          ) : null}
                          <details className="study-metadata">
                            <summary>Параметры снимка</summary>
                            <p>
                              {date(r.created_at)} ·{" "}
                              {r.n.toLocaleString("ru-RU")}{" "}
                              {plural(r.n, "профиль", "профиля", "профилей")} ·{" "}
                              {r.model}
                            </p>
                          </details>
                        </div>
                        {hasAnswers && !pending.has(r.id) && (
                          <button
                            className="text-link study-next"
                            aria-label={surveyAction + " — " + r.scenario.title}
                            onClick={() => onOpen(r.id, "validation")}
                          >
                            {surveyAction}
                            <ArrowUpRight size={15} aria-hidden="true" />
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
            <div className="pagination">
              <span>
                {filtered.length}{" "}
                {plural(
                  filtered.length,
                  "исследование",
                  "исследования",
                  "исследований",
                )}{" "}
                {pages > 1 && (
                  <>
                    {" "}
                    · страница {page + 1} из {pages}
                  </>
                )}
              </span>
              {pages > 1 && (
                <div>
                  <Button
                    aria-label="Предыдущая страница"
                    disabled={page === 0}
                    onClick={() => patch({ page: page - 1 })}
                  >
                    <ChevronLeft size={17} />
                  </Button>
                  <Button
                    aria-label="Следующая страница"
                    disabled={page === pages - 1}
                    onClick={() => patch({ page: page + 1 })}
                  >
                    <ChevronRight size={17} />
                  </Button>
                </div>
              )}
            </div>
          </section>
        </>
      ) : null}
    </>
  );
}
