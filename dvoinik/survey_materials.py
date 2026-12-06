"""Neutral, offline materials for collecting real answers to a saved scenario.

No model results or fabricated responses belong in the respondent questionnaire.
Only cells with valid simulation answers can be compared by the existing validator.
"""

from __future__ import annotations

import csv
import io
from html import escape
from zipfile import ZIP_DEFLATED, ZipFile

from .planning import live_check_plan
from .population import SEGMENTS
from .scenarios import deposit_terms
from .validate import DIGITAL_SKILLS


def comparable_cells(record):
    return [
        (sid, vid)
        for vid in record["scenario"]["variants"]
        for sid in record["scenario"]["population"]
        if record["report"].get(vid, {}).get("segments", {}).get(sid, {}).get("n", 0) > 0
    ]


def survey_template(record):
    cells = comparable_cells(record)
    if not cells:
        raise ValueError("Нет валидных ответов симуляции для сопоставления. Повторите исследование.")
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    extra = ["digital_skill"] if "senior" in record["scenario"]["population"] else []
    writer.writerow(["segment", "variant", "decision", *extra])
    suffix = ("",) if extra else ()
    writer.writerows((sid, vid, "", *suffix) for sid, vid in cells)
    return stream.getvalue()


def questionnaire(record, *, variant=None):
    scenario = record["scenario"]
    terms = deposit_terms(scenario)
    minimum = f'<p class="terms">{escape(terms)}</p>' if terms else ""
    variants = scenario["variants"]
    if variant is not None:
        variants = {variant: variants[variant]}
    instruction = (
        "Прочитайте условия предложения и выберите один ответ на вопрос."
        if variant is not None
        else "Прочитайте условия каждого предложения и выберите один ответ на вопрос."
    )
    offers = "".join(
        f'<section class="offer"><h2>Предложение {escape(vid)}</h2>'
        f'<p class="terms">{escape(text)}</p>{minimum}'
        f'<p class="question">{escape(scenario["question"])}</p>'
        '<p class="answers">☐ Да &nbsp;&nbsp;&nbsp; ☐ Нет</p>'
        '<p class="reason">Почему вы выбрали этот ответ? (необязательно)</p>'
        '<div class="writing-space"></div></section>'
        for vid, text in variants.items()
    )
    intro = f"{instruction} Правильных или неправильных ответов нет: нам важно ваше мнение."
    return _questionnaire_page("Оценка банковских предложений", intro, offers)


def _digital_skill_questionnaire():
    choices = "".join(f"<li>☐ {escape(label)}</li>" for label in DIGITAL_SKILLS.values())
    question = (
        '<section class="offer"><h2>Как вы пользуетесь мобильным банком? (необязательно)</h2>'
        f'<ul class="skill-options">{choices}<li>☐ Другое или не хочу отвечать</li></ul></section>'
    )
    return _questionnaire_page(
        "Короткий вопрос перед опросом",
        "Дополнительный вопрос для участников 60+. Выберите один ответ.",
        question,
    )


def _questionnaire_page(title, intro, content):
    return (
        """<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>"""
        + escape(title)
        + """</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f1f4f9;color:#192d40;
font:16px/1.65 "Avenir Next","Segoe UI",system-ui,sans-serif}
main{max-width:800px;margin:40px auto;background:white;padding:40px}
h1{font-size:30px;line-height:1.25;margin:0 0 20px}h2{font-size:19px;margin:0 0 15px}
.intro{color:#506579}.offer{border-top:1px solid #dce4ee;padding-top:28px;margin-top:32px}
.terms,.question{white-space:pre-wrap;overflow-wrap:anywhere}.question{font-weight:600}
.skill-options{list-style:none;padding-inline-start:0}
.answers{font-size:20px}.reason{font-size:14px;color:#506579;margin-bottom:0}
.writing-space{height:70px;border-bottom:1px solid #dce4ee}footer{font-size:13px;margin-top:36px;color:#506579}
@media(max-width:600px){main{margin:0;padding:24px}h1{font-size:25px}}
@media print{@page{size:A4;margin:18mm}body{background:white;font-size:12pt}
main{margin:0;padding:0;max-width:none}.offer{break-inside:avoid}h1{font-size:22pt}}
</style></head><body><main>
"""
        + f'<h1>{escape(title)}</h1>\n<p class="intro">{escape(intro)}</p>\n'
        + content
        + """
<footer>Это исследовательские варианты. Анкета не оформляет банковский продукт.
Не указывайте имя, телефон, номер счёта или другие персональные данные.</footer>
</main></body></html>"""
    )


def _pp(value):
    return f"{value:.1f}".replace(".", ",")


def _sample_guide(record):
    plan = live_check_plan(record)
    lines = ["", "Ориентир по размеру выборки (только для исследователя)"]
    for item in plan["comparisons"]:
        left, right = item["pair"]
        if item["n_per_variant"] is None:
            lines.append(
                f"{left} и {right}: разница в симуляции меньше 2 п.п., задайте минимальный эффект для планирования опроса."
            )
        else:
            lines.append(
                f"{left} против {right} (разница в симуляции {_pp(item['gap_pp'])} п.п.): "
                f"около {item['n_per_variant']} оценок на каждое предложение."
            )
    lines.append(
        f"Разведка на {plan['exploratory_n']} оценках на предложение заметит только разницу "
        f"от {_pp(plan['exploratory_detectable_pp'])} п.п."
    )
    lines.append(plan["assumptions"])
    lines += ["", "Вопросы для проблемных интервью"]
    lines += [f"- {q['text']}" for q in plan["questions"]]
    return "\n".join(lines) + "\n"


def _research_plan(record):
    scenario = record["scenario"]
    offers = "\n".join(f"{variant}. {text}" for variant, text in scenario["variants"].items())
    audience = ", ".join(f"{SEGMENTS[sid]['name']} ({sid})" for sid in scenario["population"])
    minimum = deposit_terms(scenario)
    if minimum:
        offers += f"\n{minimum}"
    return f"""Двойник · черновик плана живой проверки
Для исследовательской команды. Порядок показа бланков указан в README.txt.
Исследование: {scenario["title"]}
Снимок: {record["id"]}
Вопрос: {scenario["question"]}

Варианты из сохранённого исследования
{offers}

Группы в снимке
{audience}

Согласуйте до набора
Решение, которое зависит от проверки:
Основная гипотеза и один сравниваемый фактор:
Основная пара вариантов:
Критерии набора и ответственная роль:
План показов и случайного назначения (один участник — один вариант):
Основная метрика, знаменатель и обработка пропусков:
Минимально полезный эффект (п. п.) и почему он важен:
Плановый объём ответов на вариант:
Правило остановки (объём или дата):
Что делаем при неопределённом результате:
Кто проверяет качество данных и принимает решение:

Зафиксируйте работу команды
Как обычно готовится сопоставимый план:
Человеко-минуты подготовки, проверки и переделок по ролям:
Календарное ожидание отдельно от активной работы:
Какие этапы живого исследования остаются:
"""


def survey_kit(record):
    template = survey_template(record)
    scenario = record["scenario"]
    senior = "senior" in scenario["population"]
    skill_step = (
        "   Для участников 60+ покажите отдельный бланк digital-skill.html до назначения варианта.\n"
        if senior
        else ""
    )
    covered = set(comparable_cells(record))
    mapping = "\n".join(f"  {sid} — {SEGMENTS[sid]['name']}" for sid in scenario["population"])
    missing = [
        f"{sid}/{vid}"
        for vid in scenario["variants"]
        for sid in scenario["population"]
        if (sid, vid) not in covered
    ]
    guide = f"""Двойник · материалы для живого опроса
Исследование: {scenario["title"]}
Снимок: {record["id"]}

Состав комплекта
questionnaire-A.html и другие бланки — по одному предложению на файл, без результатов симуляции.
Откройте HTML в браузере. Печать и сохранение в PDF доступны через меню печати.
responses.csv — пустой шаблон ответов в UTF-8. Пустые decision намеренно не принимаются
за ответы. Запишите 0 для «нет» и 1 для «да» на вопрос анкеты.
research-plan.txt — черновик для команды: заполните и согласуйте до набора.
Участникам передавайте только нужные бланки, без ZIP и черновика.

Перед опросом
1. Определите критерии набора целевой аудитории и правила отнесения к сегментам.
   Названия ниже — группы прототипа, а не подтверждённая банковская выборка.
{skill_step}2. Случайно назначьте каждому участнику один вариант и покажите только его бланк.
   Сохраняйте исходный вопрос, условия и букву назначенного предложения при записи ответа.
3. Сравнивайте варианты на сопоставимом составе аудитории. Планируйте набор заранее;
   число двойников не задаёт необходимый размер живой выборки.
4. Не показывайте респондентам лидера, доли или объяснения модели до получения ответов.

Коды сегментов
{mapping}

Как заполнить responses.csv
Одна строка — один ответ участника на назначенный ему вариант.
segment — один из кодов выше; variant — буква показанного предложения;
decision — строго 0 или 1. Разделитель — запятая, кодировка — UTF-8.
Дублируйте строки для следующих оценок; удалите все незаполненные строки.
Шаблон содержит по одной заготовке для каждой ячейки с валидными ответами симуляции,
а не план набора и не пример состоявшегося опроса.
Не добавляйте контактные данные и персональные идентификаторы в файл загрузки.
Свободные комментарии в анкете необязательны и не входят в расчёт метрик CSV.

После опроса
В отчёте откройте вкладку «Проверка опросом», загрузите CSV, проверьте предпросмотр
и сохраните проверку. Загрузка нового файла заменяет прежний опрос, а не дополняет его.
Количество в отчёте считается по строкам CSV. Приложение не проверяет уникальность участников.
Совпадение лидера не доказывает точность прогноза. Заявленное намерение в анкете
не равно реальному оформлению продукта. Подлинность ответов сервис не проверяет.
"""
    if senior:
        codes = "\n".join(f"  {code} — {label}" for code, label in DIGITAL_SKILLS.items())
        guide += (
            "\nЦифровой навык для участников 60+\n"
            "В responses.csv поле digital_skill необязательно и заполняется только для senior.\n"
            f"{codes}\n"
            "Для ответа «Другое», отказа или пропуска оставьте поле пустым.\n"
            "В разделе «Как собраны ответы» укажите «Случайно: один человек — одно предложение»\n"
            "и «До распределения по вариантам», если именно так проводили опрос.\n"
            "При другом порядке укажите фактические условия сбора.\n"
        )
    guide += _sample_guide(record)
    if missing:
        guide += (
            "\nВ этих ячейках нет валидных ответов симуляции: " + ", ".join(missing) + ".\n"
            "Они исключены из шаблона: текущий валидатор не сможет их сопоставить.\n"
            "Для проверки всей аудитории повторите симуляцию с нужным покрытием.\n"
        )
    stream = io.BytesIO()
    with ZipFile(stream, "w", compression=ZIP_DEFLATED) as bundle:
        if senior:
            bundle.writestr("digital-skill.html", _digital_skill_questionnaire())
        for variant in scenario["variants"]:
            bundle.writestr(f"questionnaire-{variant}.html", questionnaire(record, variant=variant))
        bundle.writestr("responses.csv", template)
        bundle.writestr("README.txt", guide)
        bundle.writestr("research-plan.txt", _research_plan(record))
    return stream.getvalue()
