"""Прогон эталонного набора по моделям и карточки моделей.

Использование:

    python -m judge.runner probe          # какие маршруты живы и с какой задержкой
    python -m judge.runner run --models 5 # 100 задач × 5 моделей, можно прерывать и продолжать
    python -m judge.runner report         # карточки: pass rate, задержка, стоимость, тиры

Замер честный в двух отношениях: задачи проверяются детерминированно, а задержка — это
реальное время ответа провайдера, а не оценка. Стоимость у всех провайдеров набора нулевая;
рядом считается «стоимость по прайсу дешёвого коммерческого аналога», чтобы видеть цену
качества, если бесплатные лимиты кончатся.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from pathlib import Path

from app import db, llm
from judge import tasks as T

OUT_DIR = Path(__file__).resolve().parent / "out"
RAW = OUT_DIR / "raw.jsonl"
CANDIDATES = [
    "nvidia:nvidia/nemotron-3-ultra-550b-a55b",
    "nvidia:mistralai/mistral-large-4-1t-a52b",
    "nvidia:z-ai/glm-5.3-flash",
    "nvidia:minimaxai/minimax-m3.1-flash",
    "groq:openai/gpt-oss-120b",
    "groq:qwen/qwen3.8-27b",
    "cloudflare:@cf/openai/gpt-oss-120b",
    "openrouter:nvidia/nemotron-3-ultra-550b-a55b:free",
    "pollinations:deepseek/deepseek-v4.1-flash",
    "kilo:nvidia/nemotron-3-ultra-550b-a55b:free",
    "ovh:gpt-oss-120b",
]
# Фиксированный состав для честного сравнения: 100 задач × 5 моделей должны уложиться
# в суточные квоты. OpenRouter :free — 50/день, kilo — 18 с на запрос, они не проходят.
MODEL_PICKS = [
    "cloudflare:@cf/openai/gpt-oss-120b",
    "nvidia:nvidia/nemotron-3-ultra-550b-a55b",
    "cloudflare:@cf/qwen/qwen2.5-coder-32b-instruct",
    "openrouter:nvidia/nemotron-3-ultra-550b-a55b:free",
    "groq:openai/gpt-oss-120b",
]
# Сняты с прогона после замера: медиана ответа 100–250 с (glm-5.3-flash, minimax-m3.1-flash),
# mistral-large тратит весь лимит на reasoning. Цифры по ним сохранены в raw.jsonl.
# Прайс дешёвого коммерческого аналога, $ за 1M токенов. Нужен только для сравнения.
PRICE_IN_PER_M = 0.15
PRICE_OUT_PER_M = 0.60


async def _noop(*args, **kwargs) -> None:
    return None


def silence_db() -> None:
    """Стенд ведёт свой журнал; чужой учёт вызовов и карантин не трогаем."""
    db.log_llm_call = _noop          # type: ignore[assignment]
    db.save_quarantined = _noop      # type: ignore[assignment]
    db.forget_quarantined = _noop    # type: ignore[assignment]


async def _router():
    silence_db()
    router = llm.Router.from_config()
    return router


def _messages(task: dict) -> list[dict]:
    return [{"role": "system", "content": task["system"]},
            {"role": "user", "content": task["user"]}]


async def probe(timeout: float = 50) -> None:
    router = await _router()
    sem = asyncio.Semaphore(6)

    async def one(key: str) -> dict:
        route = router.all_routes.get(key)
        if route is None:
            return {"key": key, "ok": False, "error": "маршрут не собран (нет ключа)"}
        async with sem:
            started = time.perf_counter()
            try:
                text = await asyncio.wait_for(
                    router._call(route, [{"role": "user", "content": "Ответь одним словом: ок"}],
                                 max_tokens=256),
                    timeout=timeout)
                low = text.lower()
                bad = any(s in low for s in ("needs a paid balance", "insufficient", "not available"))
                return {"key": key, "ok": bool(text.strip()) and not bad,
                        "latency": round(time.perf_counter() - started, 2),
                        "answer": text.strip()[:60],
                        "error": "ответ-ошибка провайдера" if bad else ""}
            except Exception as e:  # noqa: BLE001 — проба не должна ронять стенд
                return {"key": key, "ok": False, "latency": round(time.perf_counter() - started, 2),
                        "error": f"{type(e).__name__}: {str(e)[:120]}"}

    results = await asyncio.gather(*(one(k) for k in CANDIDATES))
    for r in sorted(results, key=lambda x: (not x["ok"], x.get("latency", 999))):
        state = "OK " if r["ok"] else "—  "
        print(f"{state} {r['key']:<55} {r.get('latency', 0):>6.2f}s  "
              f"{r.get('error') or r.get('answer', '')}")
    alive = [r["key"] for r in results if r["ok"]]
    print(f"\nживых маршрутов: {len(alive)} из {len(CANDIDATES)}")
    await router.close()


def pick_models(router, count: int) -> list[str]:
    """Пять моделей: сначала самые быстрые по эффективному интервалу.

    Разные провайдеры лучше для квот, но медленная полоса (kilo — 18 с на запрос)
    растягивает весь прогон на полчаса. Поэтому разрешаем до двух моделей одного
    провайдера, если его полоса быстрая.
    """
    candidates = []
    for key in CANDIDATES:
        route = router.all_routes.get(key)
        if route is None:
            continue
        effective = route.lane.min_interval / max(1, int(route.lane.max_concurrent))
        candidates.append((effective, key, route.provider, route.model))
    fixed = [k for k in MODEL_PICKS if k in router.all_routes]
    if len(fixed) >= count:
        return fixed[:count]
    candidates.sort()
    picked, per_provider, models = list(fixed), {}, {k.partition(":")[2] for k in fixed}
    for _, key, provider, model in candidates:
        if model in models or per_provider.get(provider, 0) >= 2:
            continue
        picked.append(key)
        per_provider[provider] = per_provider.get(provider, 0) + 1
        models.add(model)
        if len(picked) >= count:
            break
    return picked


def load_done() -> set[tuple[str, str]]:
    done: set[tuple[str, str]] = set()
    if not RAW.exists():
        return done
    for line in RAW.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        done.add((rec["task_id"], rec["model"]))
    return done


async def run(models_count: int, parallel: int, timeout: float, retry_errors: bool,
              tasks_limit: int = 0) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    router = await _router()
    suite = interleave(T.build())
    if tasks_limit:
        suite = suite[:tasks_limit]
    chosen = pick_models(router, models_count)
    if len(chosen) < models_count:
        print(f"внимание: живых моделей только {len(chosen)}")
    print("модели:", *chosen, sep="\n  ")
    done = set() if retry_errors else load_done()
    if done:
        print(f"продолжаю: уже сделано пар {len(done)}")

    write_lock = asyncio.Lock()
    lane_sems: dict[str, asyncio.Semaphore] = {}
    global_sem = asyncio.Semaphore(parallel)
    counter = {"done": 0, "total": len(suite) * len(chosen)}

    async def one(task: dict, key: str) -> None:
        route = router.all_routes[key]
        lane_sem = lane_sems.setdefault(route.lane.name, asyncio.Semaphore(
            max(1, int(route.lane.max_concurrent))))
        async with lane_sem, global_sem:
            record = {"task_id": task["id"], "category": task["category"], "tier": task["tier"],
                      "model": key, "provider": route.provider, "at": time.time()}
            started = time.perf_counter()
            text = ""
            for attempt in range(1, 4):
                wait = route.cooldown_until - time.time()
                if 0 < wait <= 90:
                    await asyncio.sleep(min(wait, 60) + 0.5)
                try:
                    call_started = time.perf_counter()
                    text = await asyncio.wait_for(
                        router._call(route, _messages(task), max_tokens=task["max_tokens"]),
                        timeout=timeout)
                    record["attempt"] = attempt
                    record["latency"] = round(time.perf_counter() - call_started, 2)
                    ok, detail = task["grade"](text)
                    record.update(ok=ok, detail=detail[:300],
                                  in_chars=len(task["system"]) + len(task["user"]),
                                  out_chars=len(text), text=text[:1500])
                    break
                except asyncio.TimeoutError:
                    record.update(ok=False, detail="таймаут",
                                  latency=round(time.perf_counter() - started, 2))
                except Exception as e:  # noqa: BLE001 — одна неудача не должна ронять прогон
                    record.update(ok=False, detail=f"{type(e).__name__}: {str(e)[:250]}",
                                  latency=round(time.perf_counter() - started, 2))
                limited = "лимит" in str(record.get("detail", ""))
                if attempt == 3 or not limited:
                    break
            async with write_lock:
                with RAW.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(record, ensure_ascii=False) + "\n")
                counter["done"] += 1
                if counter["done"] % 25 == 0:
                    print(f"  {counter['done']}/{counter['total']} пар, "
                          f"{record['model'].split(':')[0]}:{record['category']} "
                          f"{'ok' if record['ok'] else 'FAIL'}")

    pairs = [(t, key) for t in suite for key in chosen if (t["id"], key) not in done]
    print(f"к прогону: {len(pairs)} пар")
    await asyncio.gather(*(one(t, k) for t, k in pairs))
    await router.close()
    print("прогон завершён")


# ---------------------------------------------------------------- карточки

def interleave(suite: list[dict]) -> list[dict]:
    """Перемешивает категории, чтобы тяжёлые планы не шли подряд и не выжигали квоту одним залпом."""
    order = ["plan", "extract", "route", "qa", "code", "math"]
    buckets: dict[str, list[dict]] = {c: [] for c in order}
    for task in suite:
        buckets.setdefault(task["category"], []).append(task)
    out: list[dict] = []
    while any(buckets[c] for c in order):
        for c in order:
            if buckets[c]:
                out.append(buckets[c].pop(0))
    return out


def _pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1)))))
    return ordered[idx]


def report() -> None:
    if not RAW.exists():
        raise SystemExit("нет judge/out/raw.jsonl — сначала прогон")
    records = [json.loads(line) for line in RAW.read_text(encoding="utf-8").splitlines() if line.strip()]
    suite = {t["id"]: t for t in T.build()}
    all_models = sorted({r["model"] for r in records})
    models = [m for m in all_models if m in MODEL_PICKS] or all_models
    dropped = [m for m in all_models if m not in models]
    categories = ["plan", "extract", "route", "qa", "code", "math"]

    cards = []
    for model in models:
        rows = [r for r in records if r["model"] == model]
        by_task: dict[str, dict] = {}
        for r in rows:                      # последняя попытка решает
            by_task[r["task_id"]] = r
        vals = list(by_task.values())
        passed = sum(1 for r in vals if r.get("ok"))
        lat = [r["latency"] for r in vals if r.get("latency") is not None]
        cat, cat_done = {}, {}
        for c in categories:
            ids = [i for i, t in suite.items() if t["category"] == c]
            got = [by_task[i] for i in ids if i in by_task]
            cat[c] = (sum(1 for r in got if r.get("ok")), len(ids))
            cat_done[c] = len(got)
        tin = sum(r.get("in_chars", 0) for r in vals) / 3
        tout = sum(r.get("out_chars", 0) for r in vals) / 3
        cost = tin / 1_000_000 * PRICE_IN_PER_M + tout / 1_000_000 * PRICE_OUT_PER_M
        cards.append({
            "model": model,
            "provider": vals[0]["provider"] if vals else "?",
            "calls": len(vals), "passed": passed,
            "pass_rate": passed / len(suite) if suite else 0,
            "done": len(vals),
            "quality": passed / len(vals) if vals else 0,
            "by_category": cat,
            "by_category_done": cat_done,
            "latency_mean": round(statistics.fmean(lat), 2) if lat else None,
            "latency_p50": round(_pct(lat, 0.5), 2) if lat else None,
            "latency_p95": round(_pct(lat, 0.95), 2) if lat else None,
            "timeouts": sum(1 for r in vals if not r.get("ok") and "таймаут" in str(r.get("detail", ""))),
            "limited": sum(1 for r in vals if not r.get("ok") and "лимит" in str(r.get("detail", ""))),
            "tok_in": round(tin), "tok_out": round(tout),
            "notional_usd": round(cost, 4),
        })

    # Для выбора тира нужна сопоставимая выборка: иначе модель, ответившая на 10 лёгких
    # задач, обгонит ту, что прошла все 100. Порог — 60 ответов из 100.
    eligible = [c for c in cards if c["done"] >= 60] or cards
    best_overall = max((c["pass_rate"] for c in cards), default=0)
    def rate(card, cat):
        """Доля прошедших среди ответивших: квоты не должны выглядеть как глупость модели."""
        got = card["by_category"][cat][0]
        answered = card["by_category_done"].get(cat, 0)
        return got / answered if answered else 0
    strong = max(eligible, key=lambda c: (rate(c, "plan") * 0.45 + rate(c, "qa") * 0.35
                                         + rate(c, "math") * 0.2), default=None)
    code = max(eligible, key=lambda c: rate(c, "code"), default=None)
    best_quality = max(x["quality"] for x in eligible)
    fast_pool = [c for c in eligible if c["quality"] >= 0.85 * best_quality] or eligible
    fast = min(fast_pool, key=lambda c: (c["latency_p50"] or 999), default=None)

    lines = ["# Карточки моделей", "",
             f"Набор: {len(suite)} задач (plan 10, extract 30, route 20, qa 15, code 15, math 10). "
             f"Прогон: {time.strftime('%Y-%m-%d %H:%M')}. Проверка детерминированная.", "",
             "| Модель | Провайдер | Ответила | Качество | Pass (из 100) | plan | extract | route | qa | code | math | "
             "Задержка p50 / p95, с | Токены вход/выход | $ по прайсу аналога |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for c in sorted(cards, key=lambda x: -x["pass_rate"]):
        cat = c["by_category"]
        cells = " | ".join(f"{cat[k][0]}/{cat[k][1]}" for k in categories)
        lines.append(f"| `{c['model']}` | {c['provider']} | {c['done']}/100 | "
                     f"**{c['quality']*100:.0f}%** | {c['passed']}/100 | {cells} | "
                     f"{c['latency_p50']} / {c['latency_p95']} | "
                     f"{c['tok_in']}/{c['tok_out']} | ${c['notional_usd']:.3f} |")
    if dropped:
        lines += ["", "Сняты с прогона после замера (слишком медленные или сжигают лимит):"]
        for m in dropped:
            lat = [r["latency"] for r in records if r["model"] == m and r.get("latency")]
            got = [r for r in records if r["model"] == m]
            lines.append(f"- `{m}`: {len(got)} вызовов, медиана {statistics.median(lat):.0f} с, "
                         f"прошло {sum(1 for r in got if r.get('ok'))}")
    lines += ["", "Стоимость у всех провайдеров набора — 0 ₽ (бесплатные тарифы). "
                  "Колонка «$ по прайсу аналога» — справочная: во столько обошёлся бы тот же объём "
                  "на дешёвой платной модели ($0.15/$0.60 за 1M токенов).", ""]
    if strong:
        lines.append(f"**Вывод по тирам.** `strong` → `{strong['model']}` "
                     f"(plan {rate(strong,'plan')*100:.0f}%, qa {rate(strong,'qa')*100:.0f}%).")
    if code:
        lines.append(f"`code` → `{code['model']}` (код {rate(code,'code')*100:.0f}%).")
    if fast:
        lines.append(f"`fast` → `{fast['model']}` (p50 {fast['latency_p50']} с, "
                     f"pass {fast['pass_rate']*100:.0f}%).")
    text = "\n".join(lines) + "\n"
    (OUT_DIR / "scorecards.md").write_text(text, encoding="utf-8")
    (OUT_DIR / "scorecards.json").write_text(
        json.dumps({"cards": cards, "tiers": {
            "strong": strong["model"] if strong else None,
            "code": code["model"] if code else None,
            "fast": fast["model"] if fast else None}}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    print(text)


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("probe")
    p_run = sub.add_parser("run")
    p_run.add_argument("--models", type=int, default=5)
    p_run.add_argument("--parallel", type=int, default=6)
    p_run.add_argument("--timeout", type=float, default=120)
    p_run.add_argument("--retry-errors", action="store_true")
    p_run.add_argument("--tasks", type=int, default=0, help="ограничить набор (для дымового прогона)")
    sub.add_parser("report")
    args = parser.parse_args()
    if args.cmd == "probe":
        asyncio.run(probe())
    elif args.cmd == "run":
        asyncio.run(run(args.models, args.parallel, args.timeout, args.retry_errors, args.tasks))
    else:
        from judge.scorecards import report as render_cards
        render_cards()


if __name__ == "__main__":
    main()
