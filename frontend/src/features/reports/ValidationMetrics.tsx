import { useState, type Ref } from "react";
import { Notice, decimal, percent } from "../../components";
import type { Catalog, ValidationResult } from "../../types";
import SegmentSurveyComparison from "./SegmentSurveyComparison";
export default function ValidationMetrics({
  result,
  segments,
  headingRef,
}: {
  result: ValidationResult;
  segments: Catalog["segments"];
  headingRef?: Ref<HTMLHeadingElement>;
}) {
  const [selected, setSelected] = useState("");
  const [selectedSkillPair, setSelectedSkillPair] = useState("");
  const segmentName = (sid: string) => segments[sid]?.name ?? sid;
  const availableSegments = [
    ...new Set(result.cells.map((cell) => cell.segment)),
  ];
  const activeSegment = availableSegments.includes(selected) ? selected : "";
  const comparisonSegment =
    activeSegment ||
    (availableSegments.length === 1 ? availableSegments[0] : "");
  const cells = result.cells
    .filter((cell) => !activeSegment || cell.segment === activeSegment)
    .sort((a, b) => b.error - a.error || b.survey_n - a.survey_n);
  const skills = result.digital_skill;
  const skillVariants = Object.keys(skills?.missing ?? {});
  const skillLabels = new Map(
    skills?.cells.map(({ skill, label }) => [skill, label]),
  );
  const skillPairs = [
    ...new Set(skills?.contrasts?.map(({ pair }) => pair.join(" − "))),
  ];
  const activeSkillPair = skillPairs.includes(selectedSkillPair)
    ? selectedSkillPair
    : skillPairs[0];
  const skillContrasts =
    skills?.contrasts?.filter(
      ({ pair }) => pair.join(" − ") === activeSkillPair,
    ) ?? [];
  return (
    <>
      <h3 className="validation-metrics-heading" ref={headingRef} tabIndex={-1}>
        Расхождения по сегментам
      </h3>
      {result.ranking_unavailable && (
        <Notice kind="warning">
          <strong>Общий рейтинг недоступен.</strong>{" "}
          {result.ranking_unavailable === "missing_variants"
            ? "Для общего сравнения нужны оценки каждого предложения."
            : "Доли сегментов отличаются между предложениями. Сравнивайте результаты внутри сегментов."}
        </Notice>
      )}
      <div className="validation-metrics">
        <div>
          <span>Ошибка по сопоставленным парам</span>
          <strong>
            {decimal(result.mae_conversion * 100)} <small>п.п.</small>
          </strong>
        </div>
        <div>
          <span>Оценок в опросе</span>
          <strong>{result.survey_n.toLocaleString("ru-RU")}</strong>
        </div>
        <div>
          <span>Сопоставлено пар «вариант — сегмент»</span>
          <strong>{result.matched_cells}</strong>
        </div>
      </div>
      {result.mae_interval_95_pp && (
        <p className="help">
          <strong>
            Приблизительный 95%-й интервал ошибки —{" "}
            {result.mae_interval_95_pp.map((value) => decimal(value)).join("–")}{" "}
            п.п.
          </strong>{" "}
          Учитывает случайный разброс ответов опроса при фиксированных оценках
          симуляции и составе выборки.
        </p>
      )}
      <p className="help">
        Число оценок может отличаться от числа людей. Происхождение ответов
        подтверждает организатор опроса.
      </p>
      {skills && (
        <section
          aria-labelledby="validation-digital-title"
          className="survey-comparison"
        >
          <h3 id="validation-digital-title">Цифровой навык в опросе 60+</h3>
          <p className="help">
            Доли «да» рассчитаны по ответам с указанным навыком. Сравнивайте
            варианты внутри группы и учитывайте число ответов. Общая оценка
            симуляции остаётся на уровне сегмента 60+.
          </p>
          <div
            className="table-scroll"
            role="region"
            aria-label="Ответы по цифровому навыку"
            tabIndex={0}
          >
            <table
              className="data-table"
              aria-labelledby="validation-digital-title"
            >
              <thead>
                <tr>
                  <th scope="col">Группа</th>
                  {skillVariants.map((variant) => (
                    <th scope="col" key={variant}>
                      Вариант {variant}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {[...skillLabels].map(([skill, label]) => (
                  <tr key={skill}>
                    <th scope="row">{label}</th>
                    {skillVariants.map((variant) => {
                      const cell = skills.cells.find(
                        (item) =>
                          item.variant === variant && item.skill === skill,
                      );
                      return (
                        <td key={variant}>
                          {cell
                            ? `${cell.yes} из ${cell.n} (${percent(cell.yes / cell.n)})`
                            : "—"}
                        </td>
                      );
                    })}
                  </tr>
                ))}
                <tr>
                  <th scope="row">Навык не указан</th>
                  {skillVariants.map((variant) => (
                    <td key={variant}>{skills.missing[variant]}</td>
                  ))}
                </tr>
              </tbody>
            </table>
          </div>
          {activeSkillPair && (
            <section
              className="segment-survey-comparison"
              aria-label="Разница по цифровому навыку"
            >
              <h4>Разница {activeSkillPair} в доле «да»</h4>
              {skillPairs.length > 1 && (
                <label className="field">
                  <span>Пара вариантов для сравнения по навыку</span>
                  <select
                    value={activeSkillPair}
                    onChange={(event) =>
                      setSelectedSkillPair(event.target.value)
                    }
                  >
                    {skillPairs.map((pair) => (
                      <option key={pair}>{pair}</option>
                    ))}
                  </select>
                </label>
              )}
              <ul>
                {[...skillLabels].map(([skill, label]) => {
                  const contrast = skillContrasts.find(
                    (row) => row.skill === skill,
                  );
                  const interval = contrast?.interval_95_pp;
                  return (
                    <li key={skill}>
                      <strong>{label}.</strong>{" "}
                      {contrast
                        ? `${decimal(contrast.gap_pp)} п.п.`
                        : "Для сравнения нужны ответы по обоим вариантам."}{" "}
                      {interval &&
                        `95% ДИ ${interval.map((value) => decimal(value)).join(" … ")} п.п. `}
                      {interval &&
                        interval[0] <= 0 &&
                        interval[1] >= 0 &&
                        "Направление различия неопределённо."}
                    </li>
                  );
                })}
              </ul>
              <p className="help">
                {skillContrasts.some((row) => row.interval_95_pp)
                  ? "Интервалы показаны по отдельным группам и парам. Проверьте пропуски и условия сбора перед выводом."
                  : "Описательное сравнение. Для интервала укажите случайное назначение одного варианта и замер навыка до распределения."}
              </p>
            </section>
          )}
        </section>
      )}
      {result.baseline_unavailable && (
        <Notice>
          <strong>Ошибки двух подходов пока нельзя сопоставить.</strong>{" "}
          {result.baseline_unavailable === "unknown_population"
            ? "В сохранённой оценке простого подхода не указан состав аудитории."
            : "Сегменты или их доли в опросе отличаются от аудитории простого подхода."}
        </Notice>
      )}
      {result.baseline && (
        <div className="baseline-validation">
          <h3>Двойники против простого подхода</h3>
          <div className="validation-metrics compact">
            <div>
              <span>Ошибка двойников</span>
              <strong>
                {decimal(result.baseline.twins_mae_variants * 100)}{" "}
                <small>п.п.</small>
              </strong>
            </div>
            <div>
              <span>Ошибка простого подхода</span>
              <strong>
                {decimal(result.baseline.baseline_mae_variants * 100)}{" "}
                <small>п.п.</small>
              </strong>
            </div>
            <div>
              <span>Чья ошибка ниже в этой выборке</span>
              <strong>
                {Math.abs(
                  result.baseline.twins_mae_variants -
                    result.baseline.baseline_mae_variants,
                ) < 0.005
                  ? "Одинаково"
                  : result.baseline.twins_mae_variants <
                      result.baseline.baseline_mae_variants
                    ? "Двойники"
                    : "Простой подход"}
              </strong>
            </div>
          </div>
          <p className="help">
            Сегменты и их доли совпадают с аудиторией простого подхода. Ошибки
            описывают результаты этого опроса.
          </p>
        </div>
      )}
      {availableSegments.length > 1 && (
        <div className="validation-table-filter">
          <label className="field">
            <span>Сегмент в таблице</span>
            <select
              value={activeSegment}
              onChange={(event) => setSelected(event.target.value)}
            >
              <option value="">Все сегменты</option>
              {availableSegments.map((sid) => (
                <option key={sid} value={sid}>
                  {segmentName(sid)}
                </option>
              ))}
            </select>
          </label>
          <p className="help" role="status">
            <span>
              Показано {cells.length} из {result.cells.length} пар
            </span>
            {activeSegment && cells.length === 1 && (
              <span>В этом сегменте оценивали только одно предложение.</span>
            )}
          </p>
        </div>
      )}
      {comparisonSegment && cells.length > 1 && (
        <SegmentSurveyComparison
          key={comparisonSegment}
          segment={segmentName(comparisonSegment)}
          cells={cells}
          contrasts={result.segment_contrasts?.filter(
            ({ segment }) => segment === comparisonSegment,
          )}
        />
      )}
      <div
        className="table-scroll"
        role="region"
        aria-label="Таблица расхождений"
        tabIndex={0}
      >
        <table className="data-table">
          <caption className="validation-discrepancy-caption">
            Сначала самые большие расхождения. Учитывайте число оценок в каждой
            паре.
          </caption>
          <thead>
            <tr>
              <th>Вариант</th>
              <th>Сегмент</th>
              <th>Оценок</th>
              <th>Опрос</th>
              <th>Симуляция</th>
              <th aria-sort="descending">Расхождение</th>
            </tr>
          </thead>
          <tbody>
            {cells.map((c) => (
              <tr key={c.variant + c.segment}>
                <td>{c.variant}</td>
                <td className="validation-segment">
                  {segmentName(c.segment)}
                  {segments[c.segment] && <small>{c.segment}</small>}
                </td>
                <td>{c.survey_n}</td>
                <td>{percent(c.actual)}</td>
                <td>{percent(c.predicted)}</td>
                <td className="validation-discrepancy">
                  {decimal(c.error * 100)} п.п.
                  <small>
                    {c.predicted === c.actual
                      ? "Доли совпали"
                      : c.predicted > c.actual
                        ? "Модель выше"
                        : "Модель ниже"}
                  </small>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
