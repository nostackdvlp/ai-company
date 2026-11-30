"""Точность пайплайна на контрольных ячейках.

Эталон (control_cells.csv) заполнен руками по тексту PDF: для каждой позиции
проверены две ячейки — обозначение позиции (артикул/код/модель) и цена.

Скрипт ничего не «довыводит»: сравнивает ровно то, что лежит в out/price_rows.csv.
"""
from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).parent
HYPHENS = str.maketrans({"‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "\u2060": ""})


def norm(text: str) -> str:
    return " ".join(str(text).translate(HYPHENS).split()).casefold()


def as_price(value: str) -> float | None:
    text = str(value or "").strip()
    if not text:
        return None
    return float(text)


def main() -> None:
    parsed = {
        (row["source"], row["row"]): row
        for row in csv.DictReader((HERE / "out" / "price_rows.csv").open(encoding="utf-8-sig"))
    }
    control = list(csv.DictReader((HERE / "control_cells.csv").open(encoding="utf-8")))
    stats: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    mismatches: list[str] = []

    for cell in control:
        key = (cell["source"], cell["row"])
        row = parsed.get(key)
        ok_pos = ok_price = False
        if row is None:
            mismatches.append(f"{key[0]}[{key[1]}]: позиция не найдена парсером")
        else:
            got_pos = row["article"] or row["name"]
            ok_pos = norm(got_pos) == norm(cell["expected_pos"])
            ok_price = as_price(row["price"]) == as_price(cell["expected_price"])
            if not ok_pos:
                mismatches.append(
                    f"{key[0]}[{key[1]}] позиция: ожидали {cell['expected_pos']!r}, получили {got_pos!r}")
            if not ok_price:
                mismatches.append(
                    f"{key[0]}[{key[1]}] цена: ожидали {cell['expected_price'] or '—'}, "
                    f"получили {row['price'] or '—'}")
        stats[cell["source"]][1] += 2
        stats[cell["source"]][0] += int(ok_pos) + int(ok_price)

    print("Точность по файлам (ячеек верно / всего):")
    correct = total = 0
    for source, (good, all_cells) in stats.items():
        print(f"  {source:16s} {good}/{all_cells}  {100 * good / all_cells:.0f}%")
        correct += good
        total += all_cells
    print(f"\nИТОГО: {correct}/{total} = {100 * correct / total:.1f}%")

    if mismatches:
        print("\nОшибки:")
        for line in mismatches:
            print("  -", line)

    rows = list(parsed.values())
    with_price = sum(1 for r in rows if r["price"])
    print(f"\nПокрытие: {len(rows)} позиций, с ценой {with_price}, "
          f"«по запросу» {sum(1 for r in rows if 'запрос' in r['note'])}")


if __name__ == "__main__":
    main()
