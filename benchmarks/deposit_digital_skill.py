"""Isolate digital banking skill in the senior deposit benchmark."""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
from dataclasses import replace
from itertools import product
from pathlib import Path
from statistics import mean

import openai

from benchmark import _probability
from benchmarks.deposit_assignments import print_issued_counts, reconcile
from context_study import OFFERS, SYSTEM, message
from dvoinik import engine, llm_json
from dvoinik.population import DIGITAL, DIGITAL_LABEL, build_population
from dvoinik.report_stats import difference_interval_95_pp
from dvoinik.validate import allows_digital_skill_intervals, load_survey

QUESTION = "Если бы у вас была нужная сумма, заинтересовал бы вас этот вклад?"
FORMAT = (
    "Оцени вероятность своего ответа «да» по шкале от 0 до 1. "
    'Верни JSON с одним числом "interest" в этом диапазоне.'
)
MODES = ("without_skill", "with_skill")
CHANNEL_MODES = ("with_preference", "without_preference")
GROUPS = dict(
    zip(("independent", "assisted", "offline"), (text for text, _ in DIGITAL["senior"]), strict=True)
)
GROUP_ID = {text: code for code, text in GROUPS.items()}
SEEDS = (137, 211)
N_PER_SEED = 12


def prompt(twin, variant, mode):
    if mode == "without_skill":
        twin = replace(
            twin, traits={key: value for key, value in twin.traits.items() if key != DIGITAL_LABEL}
        )
    elif mode == "without_preference":
        twin = twin.without_branch_preference()
    return f"Профиль: {twin.profile()}\n\n{OFFERS[variant]}\n{QUESTION}\n{FORMAT}"


def parse(raw):
    obj = json.loads(raw)
    interest = _probability(obj.get("interest")) if isinstance(obj, dict) else None
    if interest is None:
        raise ValueError("Ожидается число от 0 до 1 в поле interest.")
    return interest


async def collect(model, concurrency, modes=MODES):
    population = [
        (seed, twin) for seed in SEEDS for twin in build_population(N_PER_SEED, {"senior": 1}, seed)
    ]
    sem = asyncio.Semaphore(concurrency)
    async with engine._client() as client:

        async def ask(seed, twin, mode, variant):
            row = {
                "seed": seed,
                "id": twin.id,
                "group": GROUP_ID[twin.digital],
                "mode": mode,
                "variant": variant,
            }
            messages = [message("system", SYSTEM), message("user", prompt(twin, variant, mode))]
            async with sem:
                for attempt in range(1, 3):
                    try:
                        return row | {
                            "interest": parse(await llm_json.chat_json(client, model, messages, 0)),
                            "attempts": attempt,
                        }
                    except (openai.APIError, ValueError) as exc:
                        error = type(exc).__name__
            return row | {"error": error, "attempts": attempt}

        rows = await asyncio.gather(
            *(
                ask(seed, twin, mode, variant)
                for (seed, twin), mode, variant in product(population, modes, OFFERS)
            )
        )
    return rows, [
        {"seed": seed, "id": twin.id, "group": GROUP_ID[twin.digital], "profile": twin.profile()}
        for seed, twin in population
    ]


def score(rows, modes=MODES):
    index = {(r["seed"], r["id"], r["mode"], r["variant"]): r for r in rows if "error" not in r}
    keys = {(r["seed"], r["id"]): r["group"] for r in rows}
    matched = [
        key for key in keys if all((*key, mode, variant) in index for mode, variant in product(modes, OFFERS))
    ]

    def estimates(people):
        levels = {
            mode: {
                variant: mean(index[(*key, mode, variant)]["interest"] for key in people) if people else None
                for variant in OFFERS
            }
            for mode in modes
        }
        return {"n": len(people), "levels": levels}

    return {
        "requested_n": len(keys),
        "matched_n": len(matched),
        "overall": estimates(matched),
        "groups": {group: estimates([key for key in matched if keys[key] == group]) for group in GROUPS},
        "by_seed": {
            seed: {
                group: estimates([key for key in matched if key[0] == seed and keys[key] == group])
                for group in GROUPS
            }
            for seed in sorted({key[0] for key in keys})
        },
        "errors": [r for r in rows if "error" in r],
    }


def baseline_rates(baseline, model):
    if (
        not isinstance(baseline, dict)
        or baseline.get("model") != model
        or baseline.get("offers") != OFFERS
        or baseline.get("question") != QUESTION
        or baseline.get("groups") != GROUPS
    ):
        raise ValueError("Простой промпт должен использовать ту же модель, предложения, вопрос и группы.")
    rates = baseline.get("rates")
    if (
        not isinstance(rates, dict)
        or set(rates) != set(GROUPS)
        or any(
            not isinstance(pair, dict)
            or set(pair) != set(OFFERS)
            or any(_probability(value) is None for value in pair.values())
            for pair in rates.values()
        )
    ):
        raise ValueError("Для простого промпта нужны доли от 0 до 1 по каждому варианту и группе.")
    return rates


def compare(report, survey, baseline=None, *, with_intervals=False):
    if any(group not in GROUPS or variant not in OFFERS for variant, group in survey):
        raise ValueError("В опросе допустимы варианты A/B и сегменты independent, assisted, offline.")
    modes = MODES + ("simple_prompt",) if baseline is not None else MODES
    groups = {}
    for group in GROUPS:
        levels = report["groups"].get(group, {}).get("levels", {})
        if baseline is not None:
            levels = {**levels, "simple_prompt": baseline[group]}
        cells = {
            variant: {
                "n": survey.counts[variant, group],
                "yes": round(survey[variant, group] * survey.counts[variant, group]),
                "yes_share": survey[variant, group],
                "estimates": {mode: levels.get(mode, {}).get(variant) for mode in modes},
            }
            for variant in OFFERS
            if (variant, group) in survey
        }
        if not cells:
            continue
        groups[group] = cells
        for cell in cells.values():
            cell["absolute_error_pp"] = {
                mode: 100 * abs(estimate - cell["yes_share"]) if estimate is not None else None
                for mode, estimate in cell["estimates"].items()
            }
        if set(cells) == set(OFFERS):
            observed_gap = 100 * (cells["A"]["yes_share"] - cells["B"]["yes_share"])
            model_gaps = {
                mode: 100 * (cells["A"]["estimates"][mode] - cells["B"]["estimates"][mode])
                if all(cells[v]["estimates"][mode] is not None for v in OFFERS)
                else None
                for mode in modes
            }
            cells["gap_a_minus_b_pp"] = {"survey": observed_gap, **model_gaps}
            if with_intervals:
                a, b = cells["A"], cells["B"]
                low, high = difference_interval_95_pp(a["yes"], a["n"], b["yes"], b["n"])
                cells["survey_gap_interval_95_pp"] = [low, high]
                cells["survey_gap_direction"] = "A" if low > 0 else "B" if high < 0 else "uncertain"
                cells["model_direction_match"] = {
                    mode: (gap > 0) == (observed_gap > 0) if gap and (low > 0 or high < 0) else None
                    for mode, gap in model_gaps.items()
                }
            cells["gap_a_minus_b_error_pp"] = {
                mode: abs(gap - observed_gap) if gap is not None else None for mode, gap in model_gaps.items()
            }
    return groups


def _assisted_gap_extremes(cells, incomplete):
    extremes = {}
    for arm in OFFERS:
        counts = incomplete[arm]
        missing = counts.get("missing_assisted", 0) + counts.get("missing_unknown", 0)
        extra_no = missing + counts.get("unclassified_0", 0)
        extra_yes = missing + counts.get("unclassified_1", 0)
        cell = cells[arm]
        extremes[arm] = (
            cell["yes"] / (cell["n"] + extra_no),
            (cell["yes"] + extra_yes) / (cell["n"] + extra_yes),
        )
    a, b = extremes["A"], extremes["B"]
    return 100 * (a[0] - b[1]), 100 * (a[1] - b[0])


def primary_forecast_comparison(comparison, audit=None):
    """Compare fixed forecasts on the prespecified assisted-group contrast."""
    cells = comparison.get("assisted", {})
    gaps = cells.get("gap_a_minus_b_pp", {})
    observed_interval = cells.get("survey_gap_interval_95_pp")
    twin, baseline = gaps.get("with_skill"), gaps.get("simple_prompt")
    if observed_interval is None or twin is None or baseline is None:
        return None

    def gain(observed):
        return abs(observed - baseline) - abs(observed - twin)

    low, high = sorted(gain(edge) for edge in observed_interval)
    incomplete = (audit or {}).get("incomplete")
    sensitivity = (
        sorted(gain(edge) for edge in _assisted_gap_extremes(cells, incomplete))
        if incomplete is not None
        else None
    )
    decision_low = min(low, sensitivity[0]) if sensitivity is not None else low
    decision_high = max(high, sensitivity[1]) if sensitivity is not None else high
    minimum = 5
    outcome = "inconclusive"
    if decision_low > minimum:
        outcome = "with_skill"
    elif decision_high < -minimum:
        outcome = "simple_prompt"
    return {
        "group": "assisted",
        "min_gain_pp": minimum,
        "gain_pp": gain(gaps["survey"]),
        "gain_interval_95_pp": [low, high],
        "missing_sensitivity": "checked" if sensitivity is not None else "unavailable",
        "sensitivity_gain_interval_pp": sensitivity,
        "outcome": outcome,
    }


def survey_coverage(comparison):
    missing_survey, missing_model = [], []
    comparable = set()
    survey_n = survey_cells = 0
    for group, variant in product(GROUPS, OFFERS):
        key = {"variant": variant, "group": group}
        cell = comparison.get(group, {}).get(variant)
        if cell is None:
            missing_survey.append(key)
            continue
        survey_n += cell["n"]
        survey_cells += 1
        if any(value is None for value in cell["estimates"].values()):
            missing_model.append(key)
        else:
            comparable.add((group, variant))
    return {
        "survey_n": survey_n,
        "expected_cells": len(GROUPS) * len(OFFERS),
        "survey_cells": survey_cells,
        "comparable_cells": len(comparable),
        "paired_groups": [
            group for group in GROUPS if all((group, variant) in comparable for variant in OFFERS)
        ],
        "missing_survey_cells": missing_survey,
        "missing_model_cells": missing_model,
    }


def summary_markdown(report):
    def number(value, spec):
        return format(value, spec).replace(".", ",").replace("-", "−") if value is not None else "—"

    def answers(cell):
        if not cell:
            return "—"
        return f"{cell['yes']}/{cell['n']} ({number(100 * cell['yes_share'], '.1f')}%)"

    coverage = report["human_coverage"]
    protocol = report.get("survey_protocol") or {}
    with_intervals = allows_digital_skill_intervals(protocol.get("assignment"), protocol.get("skill_timing"))
    lines = ["# Опрос по вкладу для участников 60+", ""]
    if report["survey_input_kind"] == "rehearsal":
        lines += ["**Репетиция. Синтетические данные.**", ""]
    else:
        lines += [
            "Источник ответов — предоставленный CSV. Происхождение подтверждает координатор опроса.",
            "",
        ]
    lines += [
        "A — открытие в приложении. B — открытие в отделении.",
        f"Ответов в анализе — {coverage['survey_n']}. Покрыто {coverage['survey_cells']} из "
        f"{coverage['expected_cells']} сочетаний группы и варианта.",
        "",
    ]
    if with_intervals:
        lines += [
            "По протоколу каждый участник случайно получил один вариант. Навык измерили до назначения.",
            "",
        ]
    else:
        lines += [
            "Только описательное сравнение. Для интервалов нужны сведения о случайном назначении одного "
            "варианта на участника и замере навыка до назначения.",
            "",
        ]
    audit = report.get("assignment_reconciliation")
    if audit:
        lines += [
            "## Выдача бланков",
            "",
            "| Вариант | План | Выдано | В анализе | Пропуски | Ответы без группы |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
        for variant, counts in audit["counts"].items():
            lines.append(
                f"| {variant} | {counts['planned']} | {counts['issued']} | {counts['valid']} | "
                f"{counts['missing']} | {counts['unclassified']} |"
            )
        lines.append("")

    labels = {"independent": "Самостоятельно", "assisted": "С помощью", "offline": "Без интернета"}
    directions = {"A": "Выше A", "B": "Выше B", "uncertain": "Неопределённо"}
    lines += [
        "## Ответы и отличие от прогнозов",
        "",
        "| Цифровой навык | A, «да» / всего | B, «да» / всего | A − B, п. п. (95% ДИ) | Направление | "
        "Ошибка двойников, п. п. | Ошибка простого промпта, п. п. |",
        "| --- | ---: | ---: | --- | --- | ---: | ---: |",
    ]
    for group, label in labels.items():
        cells = report["human_comparison"].get(group, {})
        interval = cells.get("survey_gap_interval_95_pp") if with_intervals else None
        gap = number(cells.get("gap_a_minus_b_pp", {}).get("survey"), "+.1f")
        if interval is not None:
            low, high = interval
            gap = f"{gap} [{number(low, '+.1f')} … {number(high, '+.1f')}]"
        errors = cells.get("gap_a_minus_b_error_pp", {})
        direction = directions.get(cells.get("survey_gap_direction"), "—") if interval is not None else "—"
        lines.append(
            f"| {label} | {answers(cells.get('A'))} | {answers(cells.get('B'))} | {gap} | {direction} | "
            f"{number(errors.get('with_skill'), '.1f')} | {number(errors.get('simple_prompt'), '.1f')} |"
        )
    lines += [
        "",
        "Ошибка — абсолютное расхождение прогноза с наблюдаемой разницей A − B. "
        "При интервале, включающем ноль, направление остаётся неопределённым.",
        "",
    ]
    lines += ["## Основное сравнение прогнозов", ""]
    primary = primary_forecast_comparison(report["human_comparison"], audit) if with_intervals else None
    if not with_intervals:
        lines += ["Для вывода о выигрыше прогноза должны быть подтверждены условия расчёта интервалов.", ""]
    elif primary is None:
        lines += ["Для вывода нужны ответы по обоим каналам в группе «С помощью» и оба прогноза.", ""]
    else:
        conclusions = {
            "with_skill": "Меньшая ошибка у двойников.",
            "simple_prompt": "Меньшая ошибка у простого промпта.",
            "inconclusive": "Убедительный выигрыш по выбранному порогу не установлен.",
        }
        low, high = primary["gain_interval_95_pp"]
        point = number(primary["gain_pp"], "+.1f")
        lines += [
            f"Группа «С помощью». Разность ошибок (простой промпт минус двойники) — {point} п. п. "
            f"95% ДИ [{number(low, '+.1f')} … {number(high, '+.1f')}].",
            f"{conclusions[primary['outcome']]} Предложенный порог — {primary['min_gain_pp']} п. п.",
            "",
        ]
        sensitivity = primary["sensitivity_gain_interval_pp"]
        if sensitivity is None:
            lines += ["Вывод предварительный. Для оценки пропусков нужен регистр выдачи.", ""]
        else:
            lower, upper = [number(edge, "+.1f") for edge in sensitivity]
            lines += [f"При крайних сценариях по регистру выигрыш лежит от {lower} до {upper} п. п.", ""]
            minimum = primary["min_gain_pp"]
            if (low > minimum >= sensitivity[0]) or (high < -minimum <= sensitivity[1]):
                lines += ["Пропуски могут изменить вывод о выигрыше прогноза.", ""]
    return "\n".join(lines)


def write_summary(path, report):
    content = summary_markdown(report)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--channel-preference",
        action="store_true",
        help="Сравнить анкеты с исходным предпочтением отделения и без него, сохранив цифровой навык",
    )
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--survey", type=Path)
    parser.add_argument(
        "--assignment",
        choices=("random_one", "one_nonrandom", "all_variants"),
        help="Фактический способ назначения вариантов в опросе",
    )
    parser.add_argument(
        "--skill-timing",
        choices=("before_assignment", "after_assignment"),
        help="Когда оценили цифровой навык относительно назначения варианта",
    )
    parser.add_argument("--baseline", type=Path, help="Зафиксированные оценки простого промпта")
    parser.add_argument("--assignments", type=Path, help="Список назначений для опроса с колонкой slot")
    parser.add_argument("--assignment-sha256", help="Контрольная сумма согласованного списка назначений")
    parser.add_argument("--summary", type=Path, help="Краткое резюме опроса в Markdown")
    parser.add_argument(
        "--summary-from", type=Path, help="Сохранённый JSON сравнения для повторного экспорта"
    )
    parser.add_argument(
        "--rehearsal", action="store_true", help="Пометить синтетические ответы для репетиции"
    )
    args = parser.parse_args()
    if args.summary_from:
        if not args.summary or any(
            (
                args.compare,
                args.survey,
                args.baseline,
                args.assignments,
                args.assignment_sha256,
                args.assignment,
                args.skill_timing,
                args.output,
                args.rehearsal,
                args.channel_preference,
            )
        ):
            parser.error("--summary-from требует --summary и используется отдельно от сравнения.")
        if args.summary.resolve() == args.summary_from.resolve():
            parser.error("Укажите отдельный файл для резюме.")
        try:
            saved = json.loads(args.summary_from.read_text(encoding="utf-8"))
            if (
                not isinstance(saved, dict)
                or saved.get("survey_input_kind") not in {"csv", "rehearsal"}
                or saved.get("offers") != OFFERS
                or saved.get("question") != QUESTION
            ):
                raise ValueError("Нужен сохранённый результат сравнения с опросом.")
            write_summary(args.summary, saved)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            parser.error("Не удалось экспортировать резюме. Проверьте JSON сравнения и выходной путь.")
        return 0
    if not args.output:
        parser.error("Укажите --output.")
    if bool(args.compare) != bool(args.survey):
        parser.error("--compare и --survey указываются вместе.")
    if args.compare and args.channel_preference:
        parser.error("--channel-preference используется для отдельного запуска модели.")
    if args.baseline and not args.compare:
        parser.error("--baseline требует --compare и --survey.")
    if args.assignments and not args.compare:
        parser.error("--assignments требует --compare и --survey.")
    if args.assignment_sha256 and not args.assignments:
        parser.error("--assignment-sha256 требует --assignments.")
    if (args.summary or args.rehearsal) and not args.compare:
        parser.error("--summary и --rehearsal требуют --compare и --survey.")
    if (args.assignment or args.skill_timing) and not args.compare:
        parser.error("--assignment и --skill-timing требуют --compare и --survey.")
    if args.compare:
        inputs = (args.compare, args.survey, args.baseline, args.assignments)
        input_paths = {path.resolve() for path in inputs if path is not None}
        if args.output.resolve() in input_paths:
            parser.error("Укажите отдельный выходной файл.")
        if args.summary and args.summary.resolve() in input_paths | {args.output.resolve()}:
            parser.error("Укажите отдельный файл для резюме.")
        report = json.loads(args.compare.read_text(encoding="utf-8"))
        if report.get("offers") != OFFERS or report.get("question") != QUESTION or report.get("ablation"):
            parser.error("Отчёт использует другой протокол.")
        if report.get("survey_input_kind") == "rehearsal" and not args.rehearsal:
            parser.error(
                "Для повторной репетиции укажите --rehearsal. Для живого опроса возьмите исходный прогноз."
            )
        baseline = None
        report.pop("simple_prompt_baseline", None)
        if args.baseline:
            try:
                source = json.loads(args.baseline.read_text(encoding="utf-8"))
                baseline = baseline_rates(source, report.get("model"))
            except (OSError, ValueError) as exc:
                parser.error(str(exc))
            report["simple_prompt_baseline"] = source
        report.pop("assignment_reconciliation", None)
        report["survey_protocol"] = {
            key: value
            for key, value in {"assignment": args.assignment, "skill_timing": args.skill_timing}.items()
            if value is not None
        }
        with_intervals = allows_digital_skill_intervals(args.assignment, args.skill_timing)
        try:
            if args.assignments:
                survey, audit = reconcile(args.assignments, args.survey, GROUPS, args.assignment_sha256)
                report["assignment_reconciliation"] = audit
            else:
                survey = load_survey(args.survey)
            report["human_comparison"] = compare(report, survey, baseline, with_intervals=with_intervals)
        except (OSError, ValueError, csv.Error) as exc:
            parser.error(str(exc))
        report["human_coverage"] = survey_coverage(report["human_comparison"])
        report["primary_forecast_comparison"] = primary_forecast_comparison(
            report["human_comparison"], report.get("assignment_reconciliation")
        )
        report["survey_input_kind"] = "rehearsal" if args.rehearsal else "csv"
    else:
        model = os.getenv("LLM_MODEL")
        if not model or not os.getenv("LLM_BASE_URL") or args.concurrency < 1:
            parser.error("Нужны LLM_MODEL, LLM_BASE_URL и положительный --concurrency.")
        modes = CHANNEL_MODES if args.channel_preference else MODES
        rows, population = asyncio.run(collect(model, args.concurrency, modes))
        report = {
            "model": model,
            "offers": OFFERS,
            "question": QUESTION,
            "system": SYSTEM,
            "format": FORMAT,
            "population": population,
            "rows": rows,
            "human_comparison": None,
            **score(rows, modes),
        }
        if args.channel_preference:
            from dvoinik.population import BRANCH_PREFERENCE

            affected = {
                (p["seed"], p["id"])
                for p in population
                if f"Отношение к банкам: {BRANCH_PREFERENCE}." in p["profile"]
            }
            report.update(
                ablation="branch_preference",
                temperature=0,
                llm_json_mode=llm_json.mode(),
                request_options=llm_json.extra_body(),
                affected=score([row for row in rows if (row["seed"], row["id"]) in affected], modes),
            )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.summary:
        write_summary(args.summary, report)
    print(f"{args.output}: {report['matched_n']}/{report['requested_n']} полных профилей")
    if args.compare:
        coverage = report["human_coverage"]
        print(
            f"Ответов в опросе: {coverage['survey_n']}. "
            f"Сопоставимо сочетаний группы и варианта: {coverage['comparable_cells']}/{coverage['expected_cells']}. "
            f"Сопоставимо групп с обоими каналами: {len(coverage['paired_groups'])}/{len(GROUPS)}."
        )
        if "assignment_reconciliation" in report:
            print_issued_counts(report["assignment_reconciliation"]["counts"])
        for group, cells in report["human_comparison"].items():
            if "gap_a_minus_b_pp" not in cells:
                continue
            gap = cells["gap_a_minus_b_pp"]["survey"]
            if "survey_gap_interval_95_pp" in cells:
                low, high = cells["survey_gap_interval_95_pp"]
                direction = cells["survey_gap_direction"]
                note = (
                    "направление неопределённо"
                    if direction == "uncertain"
                    else f"выше доля «да» у {direction}"
                )
                print(f"{group} · A − B {gap:+.1f} п. п. · 95% ДИ [{low:+.1f}, {high:+.1f}] · {note}")
            else:
                print(f"{group} · A − B {gap:+.1f} п. п. · описательное сравнение")
    return 0 if report["matched_n"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
