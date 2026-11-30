"""Карточки моделей: доступность, точность на полученных ответах и итог на 100 задач.

Разделение принципиальное: отказ по квоте — это свойство провайдера, а не модели.
Если смешать их в один процент, Groq с 10 ответами выглядит хуже, чем есть, а
модель, ответившая на 100 лёгких задач, — лучше.
"""
from __future__ import annotations

import json
import statistics
import time
from pathlib import Path

from judge import tasks as T

OUT_DIR = Path(__file__).resolve().parent / "out"
RAW = OUT_DIR / "raw.jsonl"
PRICE_IN_PER_M = 0.15
PRICE_OUT_PER_M = 0.60
CATS = ["plan", "extract", "route", "qa", "code", "math"]
CAT_RU = {"plan": "план", "extract": "прайс", "route": "роль", "qa": "QA",
          "code": "код", "math": "счёт"}


def _kind(record: dict) -> str:
    detail = str(record.get("detail") or "")
    if record.get("ok"):
        return "pass"
    if detail.startswith("_RouteError") or detail.startswith("таймаут") or "ошибка запуска" in detail:
        return "no_answer"
    return "wrong"


def _pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1)))))
    return ordered[idx]


def build() -> dict:
    records = [json.loads(line) for line in RAW.read_text(encoding="utf-8").splitlines() if line.strip()]
    suite = {t["id"]: t for t in T.build()}
    models = sorted({r["model"] for r in records})

    cards = []
    for model in models:
        by_task = {}
        for r in records:
            if r["model"] == model:
                by_task[r["task_id"]] = r            # последняя попытка решает
        vals = list(by_task.values())
        kinds = [_kind(r) for r in vals]
        answered = kinds.count("pass") + kinds.count("wrong")
        passed = kinds.count("pass")
        # Только первые попытки: иначе в задержку попадает ожидание квоты, а не ответ модели.
        latency = [r["latency"] for r in vals
                   if r.get("latency") is not None and r.get("attempt") == 1]
        per_cat = {}
        for c in CATS:
            got = [by_task[i] for i, t in suite.items() if t["category"] == c and i in by_task]
            answered_c = sum(1 for r in got if _kind(r) != "no_answer")
            passed_c = sum(1 for r in got if _kind(r) == "pass")
            per_cat[c] = (passed_c, answered_c, len([i for i, t in suite.items()
                                                     if t["category"] == c]))
        tok_in = sum(r.get("in_chars", 0) for r in vals) / 3
        tok_out = sum(r.get("out_chars", 0) for r in vals) / 3
        cost = tok_in / 1_000_000 * PRICE_IN_PER_M + tok_out / 1_000_000 * PRICE_OUT_PER_M
        cards.append({
            "model": model, "provider": vals[0]["provider"],
            "answered": answered, "no_answer": kinds.count("no_answer"),
            "passed": passed, "wrong": kinds.count("wrong"),
            "accuracy": passed / answered if answered else 0.0,
            "end_to_end": passed / len(suite),
            "p50": round(statistics.median(latency), 1) if latency else None,
            "p95": round(_pct(latency, 0.95), 1) if latency else None,
            "per_category": per_cat,
            "tok_in": round(tok_in), "tok_out": round(tok_out),
            "notional_usd": round(cost, 4),
        })

    # Тир выбираем только среди моделей с сопоставимой выборкой: ≥60 полученных ответов.
    eligible = [c for c in cards if c["answered"] >= 60] or cards

    def acc(card, cat) -> float:
        passed, answered, _ = card["per_category"][cat]
        return passed / answered if answered else 0.0

    strong = max(eligible, key=lambda c: acc(c, "plan") * 0.45 + acc(c, "qa") * 0.35
                 + acc(c, "math") * 0.2)
    code = max(eligible, key=lambda c: acc(c, "code"))
    best = max(c["accuracy"] for c in eligible)
    fast_pool = [c for c in eligible if c["accuracy"] >= 0.85 * best] or eligible
    fast = min(fast_pool, key=lambda c: c["p50"] or 999)

    return {"cards": cards, "tiers": {"strong": strong["model"], "code": code["model"],
                                      "fast": fast["model"]},
            "eligible": [c["model"] for c in eligible]}


def render(data: dict) -> str:
    cards = sorted(data["cards"], key=lambda c: -c["accuracy"])
    lines = ["# Карточки моделей", "",
             f"100 задач: план 10, прайс 30, роль 20, QA 15, код 15, счёт 10. "
             f"Прогон {time.strftime('%d.%m.%Y %H:%M')}, проверка детерминированная.", "",
             "Точность считается на полученных ответах. «Итог» — сколько задач решено "
             "из 100 с учётом отказов провайдера.", "",
             "| Модель | Ответов | Точность | Итог /100 | " +
             " | ".join(CAT_RU[c] for c in CATS) +
             " | p50 / p95, с | $ по прайсу аналога |",
             "|---|---|---|---|" + "---|" * len(CATS) + "---|---|"]
    for c in cards:
        cells = []
        for cat in CATS:
            passed, answered, total = c["per_category"][cat]
            cells.append(f"{passed}/{answered}" if answered != total else f"{passed}/{total}")
        lines.append(
            f"| `{c['model']}` | {c['answered']}/100 | **{c['accuracy']*100:.0f}%** | "
            f"{c['passed']}/100 | " + " | ".join(cells) +
            f" | {c['p50']} / {c['p95']} | ${c['notional_usd']:.3f} |")
    lines += ["", "В ячейках категорий: решено / получено ответов. Отказы по квоте и таймауты "
                  "в знаменатель не входят — они видны в колонке «Ответов».", ""]

    lines += ["## Вывод по тирам", ""]
    tiers = data["tiers"]
    by_model = {c["model"]: c for c in cards}
    s, cd, f = by_model[tiers["strong"]], by_model[tiers["code"]], by_model[tiers["fast"]]
    lines += [
        f"- **strong** → `{s['model']}`: план {s['per_category']['plan'][0]}/{s['per_category']['plan'][1]}, "
        f"QA {s['per_category']['qa'][0]}/{s['per_category']['qa'][1]}, точность {s['accuracy']*100:.0f}%, "
        f"p50 {s['p50']} с.",
        f"- **code** → `{cd['model']}`: код {cd['per_category']['code'][0]}/{cd['per_category']['code'][1]}, "
        f"точность {cd['accuracy']*100:.0f}%.",
        f"- **fast** → `{f['model']}`: p50 {f['p50']} с при точности {f['accuracy']*100:.0f}%.",
    ]
    slow = [c for c in cards if (c["p50"] or 0) >= 30 and c["answered"] >= 10]
    if slow:
        lines += ["", "Не годятся в `fast` по задержке (первая попытка, без ожидания квот): " +
                  ", ".join(f"`{c['model']}` ({c['p50']} с)" for c in slow) + "."]
    quota = [c for c in cards if c["no_answer"] >= 20]
    if quota:
        lines += ["", "Упёрлись в квоты (отказов больше 20 из 100): " +
                  ", ".join(f"`{c['model']}` — {c['no_answer']}" for c in quota) +
                  ". Для объёмной работы их можно держать только как добавку."]
    return "\n".join(lines) + "\n"


def report() -> None:
    if not RAW.exists():
        raise SystemExit("нет judge/out/raw.jsonl — сначала прогон")
    data = build()
    text = render(data)
    (OUT_DIR / "scorecards.md").write_text(text, encoding="utf-8")
    (OUT_DIR / "scorecards.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(text)


if __name__ == "__main__":
    report()
