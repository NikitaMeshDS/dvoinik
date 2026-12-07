"""Движок симуляции: каждый двойник получает вариант продукта и решает, объясняя причину.

LLM: любая OpenAI-совместимая модель (on-prem vLLM/Ollama, российские модели через шлюз).
Режим mock: эвристическая модель без LLM — для демо и тестов без GPU.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import random
from collections.abc import Callable

from . import llm_cache, llm_json, ssr
from .population import SEGMENTS, Twin
from .report_stats import OTHER_OBJECTION as OTHER_OBJECTION
from .report_stats import aggregate as aggregate
from .report_stats import paired_probabilities
from .run_usage import count_cache_hit
from .scenarios import deposit_terms
from .settings import llm_base_url, llm_loopback_only

SYSTEM = (
    "Ты — конкретный клиент банка, описанный ниже. Отвечай от первого лица, как этот человек, "
    "учитывая его возраст, доход, привычки и отношение к банкам. Не будь чрезмерно позитивным: "
    "реальные клиенты часто отказываются, если не видят явной пользы.\n"
    'Ответь строго JSON: {"decision": true|false, '
    '"probability": вероятность согласия от 0 до 1, где 0 — точно нет, 1 — точно да, '
    '"objection": главная причина сомнений — одна категория из списка, даже если согласен, '
    '"quote": одна фраза от первого лица}'
)


SSR_SYSTEM = (
    "Ты — конкретный клиент банка, описанный ниже. Отвечай от первого лица, как этот человек, "
    "учитывая его возраст, доход, привычки и отношение к банкам. Не будь чрезмерно позитивным: "
    "реальные клиенты часто отказываются, если не видят явной пользы.\n"
    "Ответь на указанный вопрос одной-двумя фразами и объясни почему. Соблюдай допущения вопроса. "
    "Не выставляй числовую оценку.\n"
    'Ответь строго JSON: {"reaction": "одна-две фразы от первого лица", '
    '"objection": главная причина сомнений — одна категория из списка}'
)


BASELINE_SYSTEM = (
    "Ты — продуктовый аналитик банка. Оцени, какая доля описанной аудитории ответит «да» "
    "на вопрос по каждому предложению. Не моделируй отдельных людей: дай одну общую оценку.\n"
    'Ответь строго JSON: {"rates": {"A": 0..1, "B": 0..1, ...}}'
)


def _client():
    from httpx import URL, InvalidURL
    from openai import AsyncOpenAI, DefaultAsyncHttpxClient

    address = llm_base_url()
    http_client = None
    if llm_loopback_only():
        error = "В локальном режиме LLM_BASE_URL должен указывать на 127.0.0.1 или [::1] по HTTP(S)."
        try:
            url = URL(address)
        except InvalidURL:
            raise ValueError(error) from None
        if (
            url.scheme not in {"http", "https"}
            or url.host not in {"127.0.0.1", "::1"}
            or url.userinfo
            or url.query
            or url.fragment
        ):
            raise ValueError(error)
        http_client = DefaultAsyncHttpxClient(trust_env=False, follow_redirects=False)

    return AsyncOpenAI(
        base_url=address,
        api_key=os.getenv("LLM_API_KEY", "ollama"),
        timeout=45,
        max_retries=2,
        http_client=http_client,
    )


def _clean(text: str) -> str:
    return " ".join(text.strip().strip("«»\"'.!").lower().replace("ё", "е").split())


def _match_objection(value, objections: list[str]) -> str | None:
    """Сопоставляет ответ модели с категорией: регистр, кавычки, «ё» и однозначное вхождение.

    Небольшие модели часто возвращают «Не доверяю.» вместо «не доверяю». Неоднозначные
    и посторонние ответы не угадываются: такой ответ остаётся ошибкой формата.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    if value in objections:
        return value
    cleaned = _clean(value)
    exact = [o for o in objections if _clean(o) == cleaned]
    if len(exact) == 1:
        return exact[0]
    contained = [
        o for o in objections if _clean(o) in cleaned or (len(cleaned) >= 5 and cleaned in _clean(o))
    ]
    return contained[0] if len(contained) == 1 else None


def _parse_response(content, scenario):
    out = json.loads(content)
    if not isinstance(out, dict) or type(out.get("decision")) is not bool:
        raise ValueError("decision должен быть true или false")
    probability = out.get("probability")
    if (
        isinstance(probability, bool)
        or not isinstance(probability, (int, float))
        or not math.isfinite(probability)
        or not 0 <= probability <= 1
    ):
        raise ValueError("probability должна быть числом от 0 до 1")
    if not isinstance(out.get("quote"), str) or not out["quote"].strip():
        raise ValueError("quote должна содержать объяснение")
    objection = _match_objection(out.get("objection"), scenario["objections"]) or OTHER_OBJECTION
    # Небольшие модели часто пишут в probability уверенность в своём решении:
    # «нет, не буду рисковать» и 0,85. Цитата в таких ответах согласуется с решением,
    # поэтому вероятность «да» восстанавливается как 1 − p, а ответ помечается.
    yes_probability, inconsistent = yes_probability_from(out["decision"], probability)
    return {
        "stated": out["decision"],
        "raw_probability": probability,
        "probability": yes_probability,
        "inconsistent": inconsistent,
        "objection": objection,
        "quote": out["quote"].strip()[:1000],
    }


def yes_probability_from(decision: bool, probability: float) -> tuple[float, bool]:
    """Вероятность «да» и признак, что модель написала вместо неё уверенность в решении.

    «Нет» с 0,85 читается как уверенный отказ (вероятность «да» 0,15): у qwen3.5-9b и
    qwen3-30b-a3b цитаты и ответы в таких случаях согласуются с решением, а не с числом.
    """
    inconsistent = (decision and probability < 0.5) or (not decision and probability > 0.5)
    return (1 - probability if inconsistent else probability), inconsistent


def _decide(parsed: dict, twin: Twin, variant_text: str) -> dict:
    """Решение по названной вероятности, а не по ответу «да/нет».

    Ответ «да/нет» сводит сегмент к одному мнению: на открытых данных средняя ошибка
    двойников по ответу 32 п.п., по вероятности 21,5 п.п. (proof.py, qwen3.5-9b).
    Жребий детерминирован: тот же профиль и текст дают то же решение.
    """
    decision = ssr.draw(parsed["probability"], twin.id, twin.segment, variant_text)
    return {**parsed, "decision": decision, "objection": None if decision else parsed["objection"]}


def _parse_ssr(content, scenario):
    out = json.loads(content)
    if not isinstance(out, dict) or not isinstance(out.get("reaction"), str) or not out["reaction"].strip():
        raise ValueError("reaction должна содержать ответ клиента")
    objection = _match_objection(out.get("objection"), scenario["objections"])
    if objection is None:
        objection = OTHER_OBJECTION
    return {"reaction": out["reaction"].strip()[:1000], "objection": objection}


def respondent_messages(twin: Twin, scenario: dict, variant_text: str, *, use_ssr: bool) -> list[dict]:
    terms = deposit_terms(scenario)
    offer = f"{variant_text} {terms}" if terms else variant_text
    user = (
        f"Ты: {twin.profile()}\n\nБанк предлагает: {offer}\n\n"
        f"Вопрос: {scenario['question']}\n"
        f"Категории отказа: {', '.join(scenario['objections'])}"
    )
    system = SSR_SYSTEM if use_ssr else SYSTEM
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


async def _ask_llm(
    client,
    model,
    twin: Twin,
    scenario: dict,
    variant_text: str,
    sem,
    guard: Callable[[], None] | None = None,
    references: ssr.References | None = None,
):
    messages = respondent_messages(twin, scenario, variant_text, use_ssr=references is not None)
    identity = f"{model}|draw|raw-probability" if references is None else f"{model}|ssr:{ssr.embed_model()}"
    async with sem:
        # Check after waiting for capacity and outside the provider-error handler.
        # Access revocation must abort the run, never become a simulated refusal.
        if guard:
            guard()
        try:
            cache_key = (
                llm_cache.key(identity, messages, 0.8, references=references.sets if references else None)
                if llm_cache.enabled()
                else None
            )
            cached = llm_cache.get(cache_key) if cache_key is not None else None
            if cached is not None:
                count_cache_hit()
                return _decide(cached, twin, variant_text)
            content = await llm_json.chat_json(client, model, messages, 0.8)
            if references is None:
                rating = _parse_response(content, scenario)
            else:
                rating = await _rate_ssr(client, content, scenario, references)
            if cache_key is not None:
                llm_cache.put(cache_key, rating)
            return _decide(rating, twin, variant_text)
        except (ValueError, TypeError, IndexError, AttributeError) as exc:
            return {"error": f"Модель вернула ответ, не соответствующий JSON-схеме: {_schema_reason(exc)}."}
        except Exception as exc:
            # Не включаем тело HTTP-ответа, URL или ключ в экспортируемые отчёты.
            return {
                "error": f"Запрос к модели не выполнен ({type(exc).__name__}).",
                "error_kind": type(exc).__name__,
            }


def _schema_reason(exc: Exception) -> str:
    """Причина отказа без текста ответа модели: какое поле не прошло проверку."""
    if isinstance(exc, json.JSONDecodeError):
        return "ответ не является JSON"
    if isinstance(exc, ValueError) and str(exc):
        return str(exc).rstrip(".")[:120]
    return type(exc).__name__


async def _rate_ssr(client, content, scenario, references):
    """Ответ фразой → распределение по шкале 1–5 → доля «скорее да» и «точно да»."""
    parsed = _parse_ssr(content, scenario)
    model = ssr.embed_model()
    refs = await references.get(client, model)
    (vector,) = await ssr.embed(client, model, [parsed["reaction"]])
    distribution = ssr.pmf(vector, refs)
    probability = round(ssr.top_two(distribution), 4)
    return {
        "probability": probability,
        "objection": parsed["objection"],
        "quote": parsed["reaction"],
        "likert": distribution,
    }


# ---- эвристический режим (без LLM) ----
KEYWORDS = {
    "бесплат": {"student_reg": 0.25, "student_msk": 0.1, "self_employed": 0.15, "nonresident": 0.1},
    "кэшбэк": {"student_msk": 0.15, "young_family": 0.1, "teen": 0.05},
    "челлендж": {"teen": 0.3, "student_msk": 0.1, "senior": -0.2},
    "друз": {"teen": 0.15},
    "приложени": {"senior": -0.25},
    "отделени": {"senior": 0.25},
    "мошенник": {"senior": 0.3, "young_family": 0.05},
    "языках": {"nonresident": 0.3},
    "родном": {"nonresident": 0.2},
    "₽/мес": {"student_reg": -0.25, "student_msk": -0.1, "teen": -0.1, "young_family": -0.05},
    "комиссия": {"self_employed": -0.15, "nonresident": -0.1},
    "без комиссии": {"self_employed": 0.25, "nonresident": 0.2},
    "прогноз": {"self_employed": 0.15},
    "налог": {"self_employed": 0.15},
    "годовых": {"young_family": -0.1, "student_reg": -0.1},
    "напомним": {"young_family": 0.1, "student_reg": 0.05},
    "только сегодня": {"senior": -0.2, "young_family": -0.1, "student_msk": -0.05},
    "примерно": {"young_family": 0.15, "senior": 0.1, "self_employed": 0.1},
    "личные": {"young_family": 0.15, "teen": 0.1},
    "видит все траты": {"young_family": -0.1, "teen": -0.15},
}
BASE = {
    "student_msk": 0.35,
    "student_reg": 0.3,
    "teen": 0.3,
    "young_family": 0.3,
    "senior": 0.2,
    "self_employed": 0.3,
    "nonresident": 0.25,
}


MOTIVES = [
    "Да, мне это подходит.",
    "Скорее да. Предложение мне интересно.",
    "Да, эти условия мне подходят.",
]
REFUSALS = [
    "Скорее нет. Меня останавливает причина «{reason}».",
    "Нет, у меня есть сомнение: {reason}.",
    "Скорее нет. Главное для меня — {reason}.",
    "Отложу решение: {reason}.",
]


def _pick(options: list[str], *keys) -> str:
    """Детерминированный выбор формулировки без расхода генератора решений."""
    digest = hashlib.sha256("|".join(map(str, keys)).encode()).digest()
    return options[int.from_bytes(digest[:4], "big") % len(options)]


def _ask_mock(rng: random.Random, twin: Twin, scenario: dict, variant_text: str):
    t = variant_text.lower()
    p = BASE[twin.segment] + sum(v.get(twin.segment, 0) for k, v in KEYWORDS.items() if k in t)
    p = min(0.92, max(0.03, p + rng.gauss(0, 0.08)))
    decision = rng.random() < p
    objections, weights = scenario["objections"], []
    for reason in objections:
        weight = 1.0
        if "плата" in reason or "комисс" in reason:
            if "₽/мес" in t or "₽ в месяц" in t or "комиссия" in t:
                weight = 3.0
            elif "бесплат" in t or "без комиссии" in t:
                weight = 0.0
        if "канал" in reason and twin.segment == "senior":
            weight = 4.0 if "только в приложении" in t else 0.5
        if "мошенник" in reason and "мошенник" in t:
            weight = 0.3
        if "кэшбэк" in reason and "кэшбэк" not in t:
            weight = 0.0
        weights.append(weight)
    obj = None if decision else rng.choices(objections, weights=weights if sum(weights) else None)[0]
    if decision:
        quote = _pick(MOTIVES, twin.id, t)
    else:
        quote = _pick(REFUSALS, twin.id, t).format(reason=obj)
    return {"decision": decision, "probability": round(p, 2), "objection": obj, "quote": quote}


def simulate(
    twins: list[Twin],
    scenario: dict,
    mock: bool = False,
    seed: int = 0,
    concurrency: int = 16,
    progress: Callable[[int, int], None] | None = None,
    guard: Callable[[], None] | None = None,
    on_pairs: Callable[[list[dict]], None] | None = None,
) -> dict:
    """Оценивает варианты одной популяцией. Сбои отделены от клиентских отказов."""
    if not twins or not scenario.get("variants") or concurrency < 1:
        raise ValueError("Нужны непустая популяция, варианты и положительная параллельность.")
    if any(not isinstance(t, str) or not t.strip() for t in scenario["variants"].values()):
        raise ValueError("Текст каждого варианта должен быть заполнен.")
    results, done = {}, 0
    total = len(twins) * len(scenario["variants"])
    check_access = guard or (lambda: None)
    check_access()

    def advance():
        nonlocal done
        check_access()
        done += 1
        if progress and (done == total or done % max(1, total // 100) == 0):
            progress(done, total)

    if mock:
        for vid, text in scenario["variants"].items():
            rng = random.Random(f"{seed}-{vid}")
            results[vid] = []
            for tw in twins:
                check_access()
                results[vid].append((tw, _ask_mock(rng, tw, scenario, text)))
                advance()
    else:

        async def run():
            sem = asyncio.Semaphore(concurrency)
            references = ssr.References() if ssr.mode() == "ssr" else None
            async with _client() as client:
                model = os.getenv("LLM_MODEL", "qwen2.5:7b-instruct")

                async def ask(tw, text):
                    answer = await _ask_llm(
                        client, model, tw, scenario, text, sem, guard=check_access, references=references
                    )
                    advance()
                    return tw, answer

                first_vid, first_text = next(iter(scenario["variants"].items()))
                first = await ask(twins[0], first_text)
                if first[1].get("error_kind") in {
                    "APIConnectionError",
                    "APITimeoutError",
                    "AuthenticationError",
                    "PermissionDeniedError",
                    "NotFoundError",
                }:
                    raise ValueError("LLM недоступна: проверьте адрес API, ключ доступа и название модели.")
                for vid, text in scenario["variants"].items():
                    check_access()
                    rest = twins[1:] if vid == first_vid else twins
                    rows = await asyncio.gather(*(ask(tw, text) for tw in rest))
                    results[vid] = [first, *rows] if vid == first_vid else rows

        asyncio.run(run())
    if on_pairs is not None:
        check_access()
        on_pairs(paired_probabilities(results))
    return {vid: aggregate(rows) for vid, rows in results.items()}


def _audience_text(scenario: dict) -> str:
    return "; ".join(
        f"{SEGMENTS[sid]['name']} — {share * 100:.12g}%" for sid, share in scenario["population"].items()
    )


def _parse_baseline(content, variants):
    out = json.loads(content)
    rates = out.get("rates") if isinstance(out, dict) else None
    if not isinstance(rates, dict) or set(rates) != set(variants):
        raise ValueError("rates должны содержать все варианты")
    clean = {}
    for vid in variants:
        value = rates[vid]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError("доля должна быть числом")
        if not 0 <= value <= 1:
            raise ValueError("доля должна быть от 0 до 1")
        clean[vid] = float(value)
    return clean


def _demo_baseline(scenario: dict) -> dict:
    """Правило без профилей на заданном составе аудитории."""
    population = scenario["population"]
    base = sum(weight * BASE[segment] for segment, weight in population.items())
    rates = {}
    for vid, text in scenario["variants"].items():
        t = text.lower()
        effect = sum(
            weight * by_segment.get(segment, 0)
            for word, by_segment in KEYWORDS.items()
            if word in t
            for segment, weight in population.items()
        )
        rates[vid] = round(min(0.92, max(0.03, base + effect)), 4)
    return {"method": "demo_rule", "rates": rates, "population": dict(population)}


async def _request_json(system: str, user: str, temperature: float) -> str:
    async with _client() as client:
        return await llm_json.chat_json(
            client,
            os.getenv("LLM_MODEL", "qwen2.5:7b-instruct"),
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            temperature,
        )


def baseline_estimate(scenario: dict, mock: bool = False) -> dict:
    """Простой подход для сравнения: одна оценка по описанию аудитории, без персонажей.

    Ошибка модели не прерывает исследование: она сохраняется вместо долей.
    """
    if mock:
        return _demo_baseline(scenario)
    variants = scenario["variants"]
    user = (
        f"Аудитория: {_audience_text(scenario)}.\n"
        + (deposit_terms(scenario) + "\n" if "deposit_minimum_rub" in scenario else "")
        + f"Вопрос: {scenario['question']}\n"
        + "\n".join(f"Предложение {vid}: {text}" for vid, text in variants.items())
    )

    try:
        return {
            "method": "single_prompt",
            "population": dict(scenario["population"]),
            "rates": _parse_baseline(asyncio.run(_request_json(BASELINE_SYSTEM, user, 0)), variants),
        }
    except (ValueError, TypeError, IndexError, AttributeError):
        return {"method": "single_prompt", "error": "Модель вернула ответ, не соответствующий JSON-схеме."}
    except Exception as exc:
        return {"method": "single_prompt", "error": f"Запрос к модели не выполнен ({type(exc).__name__})."}


PARAPHRASE_SYSTEM = (
    "Перефразируй каждое банковское предложение другими словами. Сохрани все условия, числа, "
    "ограничения и смысл; не добавляй и не убирай выгоды. Длина — примерно та же.\n"
    'Ответь строго JSON: {"variants": {"A": "...", "B": "...", ...}}'
)


def paraphrase_variants(scenario: dict) -> dict[str, str]:
    """Перефразировки предложений той же моделью — для проверки чувствительности к формулировке.

    Проверяется только формат; сохранение условий нужно просмотреть глазами.
    """
    variants = scenario["variants"]
    user = "\n".join(f"{vid}: {text}" for vid, text in variants.items())

    out = json.loads(asyncio.run(_request_json(PARAPHRASE_SYSTEM, user, 0.7)))
    texts = out.get("variants") if isinstance(out, dict) else None
    if not isinstance(texts, dict) or set(texts) != set(variants):
        raise ValueError("Модель не вернула перефразировки всех предложений.")
    if any(not isinstance(t, str) or not t.strip() or len(t) > 3000 for t in texts.values()):
        raise ValueError("Перефразировка должна быть непустым текстом до 3000 символов.")
    return {vid: texts[vid].strip() for vid in variants}


REWRITE_SYSTEM = (
    "Ты — продуктовый маркетолог банка. Перепиши предложение так, чтобы снять названные "
    "причины отказа у указанных сегментов. Измени ровно один разрешённый аспект. "
    "Сохрани продукт и его ключевые условия; не добавляй выгод, цифр, каналов, бонусов или "
    "механик, которых нет в исходном тексте. Пиши коротко, "
    "как текст для клиента, не длиннее полутора исходных.\n"
    'Ответь строго JSON: {"proposal": "..."}'
)


def rewrite_offer(scenario: dict, hypothesis: dict) -> str:
    """Текст гипотезы, переписанный моделью вместо черновика по правилу."""
    user = (
        f"Контекст: {scenario.get('description', '')}\n"
        f"Вопрос клиенту: {scenario['question']}\n"
        f"Исходное предложение: {hypothesis['base_text']}\n"
        f"Сегменты: {', '.join(hypothesis['segment_names'])}\n"
        f"Причины отказа: {', '.join(hypothesis['objections']) or 'нет'}\n"
        f"Что изменить: {hypothesis['change']}\n"
        f"Черновик по правилу: {hypothesis['proposal']}"
    )

    out = json.loads(asyncio.run(_request_json(REWRITE_SYSTEM, user, 0.4)))
    text = out.get("proposal") if isinstance(out, dict) else None
    if not isinstance(text, str) or not text.strip() or len(text) > 3000:
        raise ValueError("Модель не вернула текст предложения до 3000 символов.")
    if text.strip() == hypothesis["base_text"].strip():
        raise ValueError("Модель вернула исходный текст без изменений.")
    return text.strip()
