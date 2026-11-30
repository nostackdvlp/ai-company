"""Пайплайн v0: прайс-лист PDF → таблица.

Два адаптера под реальные форматы поставщиков:

* ruled  — таблица нарисована линиями: колонки определяются по заголовку.
* lines  — таблицы без линий: позиция = строка с ценами справа перед ₽,
           многострочные названия склеиваются, «по запросу» не считается ценой.

Модель (LLM) в v0 не используется: сначала измеряем, что даёт детерминированный
код. Всё, что он не смог, помечается в поле note и попадает в отчёт.
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

import pdfplumber
from openpyxl import Workbook

DATA = Path(__file__).parent / "data"
OUT = Path(__file__).parent / "out"
WP = "\u2060"  # word joiner: поставщик вставляет его внутрь артикулов

# Артикул: содержит и буквы, и цифры, без пробелов (MLT-PS-25-350-DS, AL-16-2p8s-470x12, 1410/24).
MODEL_RE = re.compile(r"^(?=.*\d)(?=.*[A-Za-zА-Яа-я])[A-Za-zА-Яа-я0-9][\w./+_\-‐‑]{2,}$")


def clean(value) -> str:
    if value is None:
        return ""
    text = str(value).replace(WP, "").replace("\xa0", " ").replace("\u202f", " ")
    return re.sub(r"\s+", " ", text).strip()


NUM_RE = re.compile(r"^\d{1,3}(?: \d{3})*(?:[.,]\d{1,2})?$")


def money(value) -> float | None:
    """'1 352,00' → 1352.0, '246' → 246.0, иначе None."""
    text = clean(value).rstrip("₽").strip()
    if not NUM_RE.match(text):
        return None
    try:
        return float(text.replace(" ", "").replace(",", "."))
    except ValueError:
        return None


def map_columns(header: list[str]) -> dict[str, int]:
    """Индексы колонок по заголовку: порядок в прайсах разный, поэтому ищем словами."""
    idx: dict[str, int] = {}
    for i, cell in enumerate(header):
        low = cell.lower()
        if "наимен" in low:
            idx.setdefault("name", i)
        elif "код" in low or "артикул" in low:
            idx.setdefault("article", i)
        elif "п/п" in low or low.strip() in ("№", "n"):
            idx.setdefault("num", i)
        elif "без" in low and "ндс" in low:
            idx.setdefault("price_net", i)
        elif "с учет" in low or ("ндс" in low and "без" not in low):
            idx.setdefault("price_gross", i)
    return idx


def strip_on_request(name: str) -> tuple[str, str]:
    """'ПОСТ по запросу по запросу' → ('ПОСТ', 'по запросу')."""
    note = ""
    low = name.lower()
    if "по запросу" in low:
        note = "по запросу"
        name = re.sub(r"\s*цена\s+по\s+запросу\s*", " ", name, flags=re.I)
        name = re.sub(r"\s*по\s+запросу\s*", " ", name, flags=re.I)
    return clean(name), note


def parse_ruled(pdf, source: str) -> list[dict]:
    """Прайс с нарисованной сеткой."""
    records: list[dict] = []
    row_no = 0
    settings = {"vertical_strategy": "lines", "horizontal_strategy": "lines"}
    for page_no, page in enumerate(pdf.pages, 1):
        for table in page.extract_tables(settings):
            header_idx: dict[str, int] | None = None
            pending_prefix = ""  # первая строка многострочного названия
            for raw in table:
                cells = [clean(c) for c in raw]
                if not any(cells):
                    continue
                if header_idx is None or any("наимен" in c.lower() for c in cells):
                    header_idx = map_columns(cells)
                    if "name" not in header_idx:
                        header_idx = {"num": 0, "article": 1, "name": 2,
                                      "price_net": 3, "price_gross": 4}
                    continue

                def cell(key: str) -> str:
                    i = header_idx.get(key, -1)
                    return cells[i] if 0 <= i < len(cells) else ""

                name = cell("name")
                article = cell("article")
                price_net = money(cell("price_net"))
                price_gross = money(cell("price_gross"))

                # строка без номера, артикула и цен — продолжение названия сверху
                if not cell("num") and not article and price_net is None and price_gross is None:
                    pending_prefix = f"{pending_prefix} {name}".strip()
                    continue

                # текст из колонки цены — часть названия («см. прайс …»); «по запросу» — это примечание
                on_request = False
                for key in ("price_net", "price_gross"):
                    raw_value = cell(key)
                    if not raw_value or money(raw_value) is not None:
                        continue
                    if "запрос" in raw_value.lower():
                        on_request = True
                    else:
                        name = f"{name} {raw_value}".strip()

                name = f"{pending_prefix} {name}".strip()
                pending_prefix = ""
                name, note = strip_on_request(name)
                note = note or ("по запросу" if on_request else "")
                if not name:
                    continue
                row_no += 1
                records.append({
                    "source": source, "page": page_no, "row": row_no, "layout": "ruled",
                    "article": article, "name": name, "features": "",
                    "price": price_net, "price_2": price_gross, "price_3": None,
                    "note": note or ("" if price_net is not None else "цена не указана"),
                })
    return records


def take_prices(tokens: list[str]) -> tuple[list[float], list[str]]:
    """Снимает цены с правого края строки: 120 ₽ / 1 352,00 ₽ / 3,5 ₽."""
    prices: list[float] = []
    i = len(tokens) - 1
    while i >= 0:
        tok = tokens[i]
        if tok == "₽" and i >= 1 and money(tokens[i - 1]) is not None:
            prices.insert(0, money(tokens[i - 1]))
            i -= 2
            continue
        if tok.endswith("₽") and money(tok[:-1]) is not None:
            prices.insert(0, money(tok[:-1]))
            i -= 1
            continue
        break
    return prices, tokens[: i + 1]


def parse_lines(pdf, source: str) -> list[dict]:
    """Прайс без сетки: строка с ценами справа — позиция."""
    records: list[dict] = []
    row_no = 0
    for page_no, page in enumerate(pdf.pages, 1):
        words = page.extract_words(x_tolerance=1.5, y_tolerance=3)
        lines: dict[int, list[dict]] = {}
        for word in words:
            lines.setdefault(round(word["top"] / 3), []).append(word)
        for key in sorted(lines):
            toks = [clean(w["text"]) for w in sorted(lines[key], key=lambda w: w["x0"])]
            toks = [t for t in toks if t]
            if len(toks) < 3:
                continue

            prices, head = take_prices(toks)
            note = ""
            if not prices:
                tail = " ".join(head[-2:]).lower()
                if tail.endswith("по запросу"):
                    head = head[:-2]
                    note = "по запросу"
                elif head and head[-1].lower() == "запросу":
                    head = head[:-1]
                    note = "по запросу"
                else:
                    continue  # заголовок, раздел, служебная строка

            # «в наличии» / «под заказ» — не часть названия
            availability = ""
            while head and head[-1].lower() in ("наличии", "складе", "заказ"):
                tail = head.pop()
                availability = f"{tail.lower()} {availability}".strip()
                if head and head[-1].lower() == "в":
                    availability = f"в {availability}"
                    head.pop()
                if head and head[-1].lower() == "под":
                    availability = f"под {availability}"
                    head.pop()

            if len(head) < 2:
                continue
            article = head[0] if MODEL_RE.match(head[0]) else ""
            name_tokens = head[1:] if article else head
            name = " ".join(name_tokens)
            if not name:
                continue
            name, extra_note = strip_on_request(name)
            row_no += 1
            records.append({
                "source": source, "page": page_no, "row": row_no, "layout": "lines",
                "article": article, "name": name,
                "features": availability,
                "price": prices[0] if prices else None,
                "price_2": prices[1] if len(prices) > 1 else None,
                "price_3": prices[2] if len(prices) > 2 else None,
                "note": note or extra_note,
            })
    return records


LAYOUTS = {"ruled": parse_ruled, "lines": parse_lines}


def parse_file(path: Path, layout: str) -> list[dict]:
    with pdfplumber.open(path) as pdf:
        return LAYOUTS[layout](pdf, path.name)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    plan = [("mlt.pdf", "lines"), ("rms-odk.pdf", "ruled"), ("rms-sodk.pdf", "ruled")]
    all_rows: list[dict] = []
    for filename, layout in plan:
        rows = parse_file(DATA / filename, layout)
        all_rows.extend(rows)
        with_price = sum(1 for r in rows if r["price"] is not None)
        on_request = sum(1 for r in rows if r["note"] == "по запросу")
        print(f"{filename}: {len(rows)} позиций, с ценой {with_price}, «по запросу» {on_request}")

    fields = ["source", "page", "row", "layout", "article", "name", "features",
              "price", "price_2", "price_3", "note"]
    with (OUT / "price_rows.csv").open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(all_rows)

    wb = Workbook()
    ws = wb.active
    ws.title = "Позиции"
    ws.append(fields)
    for record in all_rows:
        ws.append([record[f] for f in fields])
    wb.save(OUT / "price_rows.xlsx")
    print(f"всего {len(all_rows)} позиций → {OUT/'price_rows.csv'}, {OUT/'price_rows.xlsx'}")


if __name__ == "__main__":
    main()
