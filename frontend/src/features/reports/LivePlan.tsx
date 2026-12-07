import { useEffect, useState, type Ref } from "react";
import { Button, Notice } from "../../components";
import { decimal, percent, LoadingState } from "../../components";
import type { LivePlan as Plan } from "./types";
export default function LivePlan({
  plan,
  analyticsError = "",
  mock,
  headingRef,
  onPlanningChange,
}: {
  plan: Plan | undefined;
  analyticsError?: string;
  mock: boolean;
  headingRef?: Ref<HTMLHeadingElement>;
  onPlanningChange?: (value: { baseline_rate: number; mde: number }) => void;
}) {
  const [baseline, setBaseline] = useState("50");
  const [mde, setMde] = useState("10");
  const [validationError, setValidationError] = useState("");
  useEffect(() => {
    if (plan) {
      setBaseline(String(plan.baseline_rate * 100));
      setMde(String(plan.mde * 100));
    }
  }, [plan?.baseline_rate, plan?.mde]);
  const updatePlan = (event: React.FormEvent) => {
    event.preventDefault();
    const baselineRate = Number(baseline) / 100;
    const effect = Number(mde) / 100;
    if (
      !Number.isFinite(baselineRate) ||
      !Number.isFinite(effect) ||
      baselineRate < 0.01 ||
      baselineRate > 0.99 ||
      effect < 0.02 ||
      effect > Math.min(0.5, baselineRate, 1 - baselineRate)
    ) {
      setValidationError(
        "Укажите базовую долю 1–99% и MDE от 2 п.п. в пределах доступного диапазона доли.",
      );
      return;
    }
    setValidationError("");
    onPlanningChange?.({ baseline_rate: baselineRate, mde: effect });
  };
  return (
    <section className="live-plan" aria-label="План живой проверки">
      <div className="section-heading">
        <h2 ref={headingRef} tabIndex={headingRef ? -1 : undefined}>
          <span className="validation-step" aria-hidden="true">
            1
          </span>{" "}
          Спланируйте проверку
        </h2>
        <span>Ориентир для исследователя</span>
      </div>
      {!plan ? (
        analyticsError ? (
          <p className="help">
            План недоступен. Повторите загрузку аналитики. Подготовка анкеты и
            загрузка ответов доступны ниже.
          </p>
        ) : (
          <LoadingState label="Готовим план…" />
        )
      ) : (
        <div className="live-plan-grid">
          <div>
            <h3>Сколько ответов нужно</h3>
            <Notice>
              Объём опроса считается от ваших допущений, а не от разницы в
              симуляции. Крайние синтетические доли не используются как прогноз.
            </Notice>
            <form className="planning-assumptions" onSubmit={updatePlan}>
              <label className="field">
                <span>Ожидаемая базовая доля, %</span>
                <input
                  type="number"
                  min="1"
                  max="99"
                  step="1"
                  value={baseline}
                  onChange={(event) => setBaseline(event.target.value)}
                  required
                />
              </label>
              <label className="field">
                <span>Минимальный значимый эффект (MDE), п.п.</span>
                <input
                  type="number"
                  min="2"
                  max="50"
                  step="1"
                  value={mde}
                  onChange={(event) => setMde(event.target.value)}
                  required
                />
              </label>
              <Button kind="primary" type="submit">
                Пересчитать выборку
              </Button>
            </form>
            {validationError && <Notice kind="error">{validationError}</Notice>}
            {plan.comparisons.length ? (
              <div className="table-scroll">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Сравнение</th>
                      <th>Наблюдение в симуляции</th>
                      <th>Оценок на предложение при заданном MDE</th>
                    </tr>
                  </thead>
                  <tbody>
                    {plan.comparisons.map((c) => (
                      <tr key={c.pair.join("-")}>
                        <td>
                          {c.pair[0]} против {c.pair[1]}
                        </td>
                        <td>
                          {percent(c.rates[0])} / {percent(c.rates[1])}
                          <small> · {decimal(c.gap_pp)} п.п.</small>
                        </td>
                        <td>
                          <strong>
                            {c.n_per_variant === null
                              ? "без расчёта при разнице < 2 п.п."
                              : "≈ " + c.n_per_variant.toLocaleString("ru-RU")}
                          </strong>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="help">Для расчёта нужны два варианта с ответами.</p>
            )}
            <p className="plan-callout">
              Разведка на {plan.exploratory_n} оценках на предложение заметит
              только разницу от{" "}
              <strong>{decimal(plan.exploratory_detectable_pp)} п.п.</strong>{" "}
              Используйте её, чтобы проверить формулировки и причины, а не чтобы
              выбрать победителя.
            </p>
            {plan.focus_segments.length > 0 && (
              <>
                <h3>Проверить отдельно</h3>
                <ul className="plan-list">
                  {plan.focus_segments.map((s) => (
                    <li key={s.segment}>
                      <strong>{s.name}</strong>: в симуляции лидирует вариант{" "}
                      {s.leader} (+{decimal(s.gap_pp)} п.п. к общему лидеру)
                    </li>
                  ))}
                </ul>
              </>
            )}
            <p className="help">
              {plan.assumptions}
              {mock
                ? " Демо-доли получены по правилам: расчёт показывает механизм планирования."
                : ""}
            </p>
          </div>
          <div>
            <h3>Вопросы для интервью</h3>
            <ol className="plan-questions">
              {plan.questions.map((q) => (
                <li key={q.text}>
                  {q.text}
                  <small>{q.source}</small>
                </li>
              ))}
            </ol>
            <p className="help">
              Вопросы о прошлом опыте, а не о мнении. Причины взяты из
              синтетических ответов и требуют проверки на людях. План и вопросы
              входят в комплект опроса.
            </p>
          </div>
        </div>
      )}
    </section>
  );
}
