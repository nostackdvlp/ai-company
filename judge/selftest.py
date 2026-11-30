"""Проверка самого стенда: задачи, эталоны и грейдеры должны сходиться без моделей."""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from judge import tasks as T  # noqa: E402


def main() -> int:
    suite = T.build()
    print(f"задач: {len(suite)}  по категориям: {dict(Counter(t['category'] for t in suite))}")
    failures: list[str] = []

    if len(suite) != 100:
        failures.append(f"ожидали 100 задач, собралось {len(suite)}")

    for t in suite:
        if t["category"] in ("code",):
            ok, detail = t["grade"](t["ref"])
            if not ok:
                failures.append(f"{t['id']}: эталонное решение не прошло свои же тесты — {detail}")
        if "answer" in t:
            ok, detail = t["grade"](t["answer"])
            if not ok:
                failures.append(f"{t['id']}: эталонный ответ не прошёл грейдер — {detail}")
        if t["category"] == "math":
            ok, detail = t["grade"](str(t["expected"]))
            if not ok:
                failures.append(f"{t['id']}: число не распознано — {detail}")
        if t["category"] == "qa":
            ok, detail = t["grade"](json.dumps({"verdict": t["expected"], "reason": "нарушен пункт 1"}))
            if not ok:
                failures.append(f"{t['id']}: грейдер вердикта сломан — {detail}")

    # негативные проверки: мусор не должен проходить
    negatives = [
        ("plan-01", "не json"),
        ("plan-01", json.dumps({"tasks": []})),
        ("extract-01", "ответ: не знаю"),
        ("code-01", "def money(v):\n    return 'x'\n"),
        ("qa-01", json.dumps({"verdict": "approve", "reason": "всё хорошо"})),
    ]
    by_id = {t["id"]: t for t in suite}
    for tid, text in negatives:
        ok, _ = by_id[tid]["grade"](text)
        if ok:
            failures.append(f"{tid}: мусорный ответ принят")

    if failures:
        print("\nПРОБЛЕМЫ:")
        for f in failures:
            print(" -", f)
        return 1
    print("стенд корректен: эталоны проходят, мусор отклоняется")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
