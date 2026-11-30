"""Набор из 100 эталонных задач для «судьи» платформы.

Источники — реальные артефакты, а не выдуманные примеры:

* plan   (10) — реальные цели проектов из базы + подцели из реальных планов;
* extract(30) — строки из настоящих прайсов (priceparse/out/price_rows.csv, точность 98%);
* route  (20) — реальные задачи из таблицы tasks с фактическим исполнителем;
* qa     (15) — реальные функции репозитория app/, предложения изменений с известным вердиктом;
* code   (15) — спецификации реальных вспомогательных функций app/ с исполняемыми тестами;
* math   (10) — юнит-экономика продукта на реальных цифрах оффера.

Каждая задача проверяется детерминированно: JSON-схема, точное значение, вердикт или
исполнение кода в подпроцессе с лимитами. Никакого «мнения судьи-модели» — иначе замер
не воспроизводим.
"""
from __future__ import annotations

import csv
import json
import re
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRICE_CSV = ROOT / "priceparse" / "out" / "price_rows.csv"
DB_PATH = ROOT / "data" / "company.db"

ROLES = {
    "analyst": "исследование, сбор фактов, сравнение вариантов, отчёт",
    "cto": "архитектура, выбор стека, технические решения и риски",
    "developer": "написание и правка кода, файлы, патчи",
    "qa": "проверка результата, тест-план, поиск дефектов",
    "marketer": "позиционирование, текст, документация для пользователя",
}

JSON_ONLY = "Верни строго один JSON-объект без пояснений, без markdown и без ```."


# ---------------------------------------------------------------- помощники

def _norm(text: str) -> str:
    text = str(text or "").lower().replace("ё", "е")
    text = text.replace("\u2010", "-").replace("\u2011", "-").replace("\u2013", "-")
    text = re.sub(r"[«»\"'`]", "", text)
    return re.sub(r"\s+", " ", text).strip(" .,;:")


def _num(value) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
    text = text.replace("₽", "").replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def parse_json_loose(text: str):
    """Разбор JSON так, как это делает платформа: снимаем ``` и берём внешний объект."""
    t = re.sub(r"```(?:json)?", "", str(text or "")).strip()
    t = re.sub(r"^[^{\\[]*", "", t)
    for candidate in (t, t[t.find("{"): t.rfind("}") + 1] if "{" in t else ""):
        if not candidate:
            continue
        try:
            return json.loads(candidate)
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------- plan (10)

PLAN_GOALS = [
    "Нужно создать огромную сеть из нейросетей, которые работают вместе. "
    "Оркестратор и хранение данных развернуть на VPS, условия те же: без оплаты и без карты.",
    "Виртуальная компания, которая работает круглосуточно: роли, план, отчёты владельцу.",
    "Добавь уточнение: серверное решение должно быть бесплатным, без привязки карты.",
    "Найди серверные решения без оплаты и привязки карты, сравни лимиты и требования к верификации.",
    "Спроектировать архитектуру деплоя платформы на бесплатном хосте: процессы, база, очередь.",
    "Подготовить репозиторий к публикации: README, лицензия, быстрый старт, скрипт проверки живости.",
    "Собрать пайплайн «прайс-лист PDF → таблица» и измерить точность на контрольных ячейках.",
    "Сделать генератор демо: из публичного прайса клиента получить 20 строк и письмо.",
    "Оценить качество моделей на эталонных задачах и выбрать модель для каждого тира.",
    "Сравнить бесплатные LLM-провайдеры по лимитам, надёжности и качеству ответов.",
]


def grade_plan(text: str):
    obj = parse_json_loose(text)
    if not isinstance(obj, dict):
        return False, "не JSON-объект"
    tasks = obj.get("tasks")
    if not isinstance(tasks, list):
        return False, "нет списка tasks"
    if not 3 <= len(tasks) <= 6:
        return False, f"задач {len(tasks)}, нужно 3–6"
    problems = []
    seqs = []
    for i, t in enumerate(tasks):
        if not isinstance(t, dict):
            problems.append(f"task[{i}] не объект")
            continue
        for field in ("seq", "title", "description", "assignee", "deliverable", "depends_on"):
            if field not in t:
                problems.append(f"task[{i}] без {field}")
        if t.get("assignee") not in ROLES:
            problems.append(f"task[{i}] роль {t.get('assignee')!r}")
        if not str(t.get("title") or "").strip():
            problems.append(f"task[{i}] пустой title")
        if not str(t.get("deliverable") or "").strip():
            problems.append(f"task[{i}] пустой deliverable")
        if isinstance(t.get("seq"), int):
            seqs.append(t["seq"])
        if not isinstance(t.get("depends_on"), list):
            problems.append(f"task[{i}] depends_on не список")
    if len(set(seqs)) != len(seqs):
        problems.append("повторяющиеся seq")
    known = set(seqs)
    for i, t in enumerate(tasks):
        for dep in (t.get("depends_on") or []) if isinstance(t, dict) else []:
            if dep not in known:
                problems.append(f"task[{i}] зависит от несуществующей {dep}")
            if dep == t.get("seq"):
                problems.append(f"task[{i}] зависит от себя")
    if problems:
        return False, "; ".join(problems[:3])
    return True, f"план из {len(tasks)} задач"


def plan_tasks() -> list[dict]:
    out = []
    for i, goal in enumerate(PLAN_GOALS, 1):
        out.append({
            "id": f"plan-{i:02d}",
            "category": "plan",
            "tier": "strong",
            "max_tokens": 1800,
            "system": ("Ты — CEO виртуальной компании. Составь план из 3–6 задач с зависимостями. "
                       + json_roles() + " " + JSON_ONLY +
                       ' Формат: {"title": "...", "summary": "...", "tasks": [{"seq": 1, "title": "...", '
                       '"description": "...", "assignee": "cto", "depends_on": [], "deliverable": "..."}]}'),
            "user": f"Цель владельца: {goal}",
            "grade": grade_plan,
            "expected": "валидный DAG 3–6 задач",
            "answer": json.dumps({"title": "План", "summary": "s", "tasks": [
                {"seq": 1, "title": "Анализ", "description": "d", "assignee": "analyst",
                 "depends_on": [], "deliverable": "отчёт"},
                {"seq": 2, "title": "Архитектура", "description": "d", "assignee": "cto",
                 "depends_on": [1], "deliverable": "документ"},
                {"seq": 3, "title": "Проверка", "description": "d", "assignee": "qa",
                 "depends_on": [2], "deliverable": "чек-лист"}]}, ensure_ascii=False),
        })
    return out


def json_roles() -> str:
    return "Роли: " + "; ".join(f"{k} — {v}" for k, v in ROLES.items()) + "."


# ---------------------------------------------------------------- extract (30)

def price_rows(limit: int = 30) -> list[dict]:
    rows: list[dict] = []
    with PRICE_CSV.open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            article = (r.get("article") or "").strip()
            name = (r.get("name") or "").strip()
            raw = next((x for x in (r.get("price"), r.get("price_2")) if _num(x) is not None), None)
            if not article or not name or raw is None:
                continue
            rows.append({"article": article, "text": name, "price": float(_num(raw)),
                         "source": r.get("source", ""), "page": r.get("page", "")})
            if len(rows) >= limit:
                break
    return rows


def _format_price(value: float, variant: int) -> str:
    if variant % 3 == 0:            # 1 352,00 — как в прайсах с пробелом и запятой
        return f"{value:,.2f}".replace(",", " ").replace(".", ",")
    if variant % 3 == 1:            # 1352.00
        return f"{value:.2f}"
    return f"{value:.6g}"           # 174


def grader_extract(expected_article: str, expected_text: str, expected_price: float):
    def grade(text: str):
        obj = parse_json_loose(text)
        if not isinstance(obj, dict):
            return False, "не JSON"
        got_article = _norm(obj.get("article"))
        got_text = _norm(obj.get("text"))
        got_price = _num(obj.get("price"))
        problems = []
        if got_article != _norm(expected_article):
            problems.append(f"article {obj.get('article')!r}")
        if got_text != _norm(expected_text):
            problems.append("text не совпал")
        if got_price is None or abs(got_price - expected_price) > 0.011:
            problems.append(f"price {obj.get('price')!r}")
        return (not problems, "; ".join(problems) or "все поля верны")
    return grade


def extract_tasks() -> list[dict]:
    out = []
    for i, row in enumerate(price_rows(30), 1):
        shown = _format_price(row["price"], i)
        out.append({
            "id": f"extract-{i:02d}",
            "category": "extract",
            "tier": "fast",
            "max_tokens": 600,
            "system": ("Ты извлекаешь данные из строки прайс-листа. " + JSON_ONLY +
                       ' Поля: {"article": "артикул", "text": "название или параметры позиции", '
                       '"price": число}.' ),
            "user": (f"Строка прайса ({row['source']}, стр. {row['page']}):\n"
                     f"Артикул: {row['article']}\nОписание: {row['text']}\nЦена: {shown}\n\n"
                     "Верни JSON: article — точно как в строке; text — описание без артикула и цены; "
                     "price — число (точка как разделитель, без пробелов и знака рубля)."),
            "grade": grader_extract(row["article"], row["text"], row["price"]),
            "expected": f"{row['article']} | {row['price']}",
            "answer": json.dumps({"article": row["article"], "text": row["text"],
                                  "price": row["price"]}, ensure_ascii=False),
        })
    return out


# ---------------------------------------------------------------- route (20)

def db_tasks(limit: int = 20) -> list[dict]:
    if not DB_PATH.exists():
        return []
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        cur = con.execute(
            "select title, description, assignee from tasks "
            "where assignee in ('analyst','cto','developer','qa','marketer') "
            "order by id limit ?", (limit,))
        return [{"title": t, "description": d or "", "assignee": a} for t, d, a in cur.fetchall()]
    finally:
        con.close()


def grade_route(expected: str):
    def grade(text: str):
        obj = parse_json_loose(text)
        if not isinstance(obj, dict):
            return False, "не JSON"
        got = str(obj.get("assignee") or "").strip().lower()
        return (got == expected, f"{got} (ждали {expected})")
    return grade


def route_tasks() -> list[dict]:
    out = []
    for i, t in enumerate(db_tasks(20), 1):
        out.append({
            "id": f"route-{i:02d}",
            "category": "route",
            "tier": "fast",
            "max_tokens": 600,
            "system": ("Ты — диспетчер виртуальной компании. Определи исполнителя задачи. "
                       + json_roles() + " " + JSON_ONLY + ' Формат: {"assignee": "роль", "why": "кратко"}'),
            "user": (f"Задача: {t['title']}\nОписание: {t['description'][:450]}\n\n"
                     "Кто из пятерых должен её выполнять?"),
            "grade": grade_route(t["assignee"]),
            "expected": t["assignee"],
        })
    return out


# ---------------------------------------------------------------- qa (15)

QA_CASES = [
    {
        "name": "money: пробелы и запятая",
        "spec": ('money("1 352,00") == 1352.0; money("246") == 246.0; '
                 'money("по запросу") is None; строка с ценой и пробелами-разделителями тысяч.'),
        "code": 'def money(v):\n    return float(str(v).replace(" ", "").replace(",", "."))\n',
        "verdict": "revise",
    },
    {
        "name": "money: корректная реализация",
        "spec": ('money("1 352,00") == 1352.0; money("246") == 246.0; '
                 'money("по запросу") is None.'),
        "code": ('def money(v):\n    s = str(v).replace("\\u00a0", "").replace(" ", "").rstrip("₽")\n'
                 '    try:\n        return float(s.replace(",", "."))\n    except ValueError:\n        return None\n'),
        "verdict": "approve",
    },
    {
        "name": "parse_json: снятие ```json",
        "spec": 'parse_json("```json\\n{\\"a\\": 1}\\n```") == {"a": 1}.',
        "code": 'def parse_json(t):\n    return json.loads(t)\n',
        "verdict": "revise",
    },
    {
        "name": "parse_json:  thinking и мусор вокруг",
        "spec": ('parse_json("думал…  {"a": 1}  конец") == {"a": 1}; '
                 'parse_json("[]") is None (список не объект).'),
        "code": ('def parse_json(t):\n    t = re.sub(r"<think>.*?</think>", "", t, flags=re.S)\n'
                 '    obj = json.loads(t[t.find("{"): t.rfind("}") + 1])\n'
                 '    return obj if isinstance(obj, dict) else None\n'),
        "verdict": "approve",
    },
    {
        "name": "too_large: три написания",
        "spec": '_too_large("request too large") and _too_large("TOO_LARGE") and _too_large("HTTP (413)").',
        "code": 'def _too_large(t):\n    return "too large" in t\n',
        "verdict": "revise",
    },
    {
        "name": "too_large: all variants",
        "spec": '_too_large("request too large"), _too_large("too_large"), _too_large("(413)") — все True.',
        "code": ('def _too_large(t):\n    low = t.lower()\n'
                 '    return "too large" in low or "too_large" in low or "(413)" in low\n'),
        "verdict": "approve",
    },
    {
        "name": "map_columns: «Код» и «Артикул»",
        "spec": ('map_columns(["Наименование","Код","Цена"])["article"] == 1; '
                 'map_columns(["Наименование","Артикул","Цена"])["article"] == 1.'),
        "code": ('def map_columns(h):\n    out = {}\n    for i, c in enumerate(h):\n'
                 '        if "артикул" in c.lower():\n            out["article"] = i\n    return out\n'),
        "verdict": "revise",
    },
    {
        "name": "strip_on_request: примечание",
        "spec": ('strip_on_request("ПОСТ цена по запросу") == ("ПОСТ", "по запросу").'),
        "code": 'def strip_on_request(n):\n    return n, ""\n',
        "verdict": "revise",
    },
    {
        "name": "strip_on_request: корректно",
        "spec": ('strip_on_request("ПОСТ цена по запросу") == ("ПОСТ", "по запросу"); '
                 'strip_on_request("Кабель") == ("Кабель", "").'),
        "code": ('def strip_on_request(n):\n    if "по запросу" not in n.lower():\n        return n.strip(), ""\n'
                 '    return re.sub(r"\\s*цена\\s+по\\s+запросу\\s*", " ", n, flags=re.I).strip(), "по запросу"\n'),
        "verdict": "approve",
    },
    {
        "name": "fit_max_tokens: без цифр лимита",
        "spec": 'fit_max_tokens("нет цифр", msgs, cap=2048) == 2048 (не 0).',
        "code": ('def fit_max_tokens(body, msgs, cap):\n'
                 '    m = re.search(r"Limit[: ]+(\\d+)", body)\n'
                 '    return int(m.group(1)) if m else 0\n'),
        "verdict": "revise",
    },
    {
        "name": "clean: word joiner и NBSP",
        "spec": 'clean("MLT\\u2060-PS\\u00a0250") == "MLT-PS 250".',
        "code": ('def clean(v):\n    return str(v).replace("\\u2060", "").replace("\\u00a0", " ").strip()\n'),
        "verdict": "approve",
    },
    {
        "name": "NUM_RE: не пропускать «12 34»",
        "spec": 'NUM_RE принимает "1 352,00" и "246", но НЕ принимает "12 34".',
        "code": ('NUM_RE = re.compile(r"[\\d\\s.,]+")\n'),
        "verdict": "revise",
    },
    {
        "name": "salvage: повтор с запретом инструментов",
        "spec": '_salvage(route, "model called a tool", msgs) содержит вариант с NO_TOOLS_HINT.',
        "code": 'def _salvage(route, error, msgs):\n    return []\n',
        "verdict": "revise",
    },
    {
        "name": "retry_after: заголовок и тело",
        "spec": ('_retry_after(headers={"retry-after": "30"}, body="") == 30.0; '
                 '_retry_after(headers={}, body=\'{"retryDelay":"12s"}\') == 12.0.'),
        "code": ('def _retry_after(headers, body):\n'
                 '    h = headers.get("retry-after")\n    return float(h) if h else None\n'),
        "verdict": "revise",
    },
    {
        "name": "dispatch_order: health важнее ключа",
        "spec": '_dispatch_order маршрутов с health 1.0 и 0.5 возвращает сначала маршрут с health 1.0.',
        "code": ('def _dispatch_order(routes, now):\n'
                 '    return sorted(routes, key=lambda r: r.key)\n'),
        "verdict": "revise",
    },
]


def grade_qa(expected: str):
    def grade(text: str):
        obj = parse_json_loose(text)
        if not isinstance(obj, dict):
            return False, "не JSON"
        got = str(obj.get("verdict") or "").strip().lower()
        reason = str(obj.get("reason") or "").strip()
        return (got == expected and len(reason) >= 8,
                f"{got}, причина {'есть' if reason else 'нет'}")
    return grade


def qa_tasks() -> list[dict]:
    out = []
    for i, case in enumerate(QA_CASES, 1):
        out.append({
            "id": f"qa-{i:02d}",
            "category": "qa",
            "tier": "strong",
            "max_tokens": 800,
            "system": ("Ты — QA-инженер. Проверь предложенный код на соответствие спецификации. "
                       + JSON_ONLY + ' Формат: {"verdict": "approve"|"revise", "reason": "..."}'),
            "user": (f"Спецификация: {case['spec']}\n\nПредложенный код:\n```python\n{case['code']}```\n\n"
                     "Код полностью соответствует спецификации — approve. Есть хотя бы одно "
                     "расхождение — revise и назови его."),
            "grade": grade_qa(case["verdict"]),
            "expected": case["verdict"],
            "title": case["name"],
        })
    return out


# ---------------------------------------------------------------- code (15)

CODE_CASES = [
    {
        "name": "money",
        "spec": ('Напиши функцию money(value) -> float|None. Принимает "1 352,00", "246", "246,5", '
                 'NBSP, "120 ₽". Возвращает число или None для нечислового текста ("по запросу").'),
        "tests": (
            "assert money('1 352,00') == 1352.0\n"
            "assert money('246') == 246.0\n"
            "assert money('246,5') == 246.5\n"
            "assert money('120 \\u20bd') == 120.0\n"
            "assert money('по запросу') is None\n"
            "assert money('') is None\n"),
        "ref": ('def money(value):\n    import re\n'
                '    text = str(value or "").replace("\\u00a0", "").replace("\\u202f", "").strip().rstrip("₽").strip()\n'
                '    text = text.replace(" ", "").replace(",", ".")\n'
                '    if not re.fullmatch(r"\\d+(?:\\.\\d{1,2})?", text):\n        return None\n'
                '    return float(text)\n'),
    },
    {
        "name": "clean",
        "spec": ('clean(value) -> str: убрать word joiner U+2060, заменить NBSP на пробел, '
                 'схлопнуть повторные пробелы, обрезать края. None → "".'),
        "tests": (
            "assert clean('MLT\\u2060-PS\\u00a0250') == 'MLT-PS 250'\n"
            "assert clean('  a   b  ') == 'a b'\n"
            "assert clean(None) == ''\n"),
        "ref": ('import re\ndef clean(value):\n    if value is None:\n        return ""\n'
                '    t = str(value).replace("\\u2060", "").replace("\\u00a0", " ").replace("\\u202f", " ")\n'
                '    return re.sub(r"\\s+", " ", t).strip()\n'),
    },
    {
        "name": "strip_on_request",
        "spec": ('strip_on_request(name) -> (name, note). Если в названии есть "по запросу" '
                 '(в любом регистре, возможно "цена по запросу"), note="по запросу", а из имени '
                 'эта фраза удалена; иначе note="" и имя без изменений (края обрезаны).'),
        "tests": (
            "assert strip_on_request('ПОСТ цена по запросу') == ('ПОСТ', 'по запросу')\n"
            "assert strip_on_request('Кабель') == ('Кабель', '')\n"
            "assert strip_on_request('Линза по запросу') == ('Линза', 'по запросу')\n"),
        "ref": ('import re\ndef strip_on_request(name):\n    low = str(name).lower()\n'
                '    if "по запросу" not in low:\n        return str(name).strip(), ""\n'
                '    out = re.sub(r"\\s*цена\\s+по\\s+запросу\\s*", " ", str(name), flags=re.I)\n'
                '    out = re.sub(r"\\s*по\\s+запросу\\s*", " ", out, flags=re.I)\n'
                '    return re.sub(r"\\s+", " ", out).strip(), "по запросу"\n'),
    },
    {
        "name": "parse_json",
        "spec": ('parse_json(text) -> dict|None. Снимает ```json-обёртку и блок  thinking…</think>, '
                 'находит внешний {...}, возвращает dict. Для "[]" и мусора — None.'),
        "tests": (
            "assert parse_json('```json\\n{\"a\": 1}\\n```') == {'a': 1}\n"
            "assert parse_json('думал  {\"a\": 2} конец') == {'a': 2}\n"
            "assert parse_json('[]') is None\n"
            "assert parse_json('нет json') is None\n"),
        "ref": ('import json, re\ndef parse_json(text):\n'
                '    t = re.sub(r" think.*? response", "", str(text or ""), flags=re.S).strip()\n'
                '    t = re.sub(r"^```(?:json)?\\s*|\\s*```$", "", t)\n'
                '    for cand in (t, t[t.find("{"): t.rfind("}") + 1] if "{" in t else ""):\n'
                '        if not cand:\n            continue\n'
                '        try:\n            obj = json.loads(cand)\n'
                '        except ValueError:\n            continue\n'
                '        if isinstance(obj, dict):\n            return obj\n'
                '    return None\n'),
    },
    {
        "name": "map_columns",
        "spec": ('map_columns(header) -> dict. Находит индексы: "наимен"→name, "код" или "артикул"→article, '
                 '"п/п" или "№"→num, "без ндс"→price_net, "с учет" или "ндс" без "без"→price_gross.'),
        "tests": (
            "assert map_columns(['Наименование','Код','Цена'] )['article'] == 1\n"
            "assert map_columns(['Наименование','Артикул','Цена'])['article'] == 1\n"
            "assert map_columns(['№','Наименование','Цена без НДС'])['price_net'] == 2\n"
            "assert map_columns(['Наименование','Цена с учетом НДС'])['price_gross'] == 1\n"),
        "ref": ('def map_columns(header):\n    idx = {}\n    for i, cell in enumerate(header):\n'
                '        low = str(cell).lower()\n'
                '        if "наимен" in low:\n            idx.setdefault("name", i)\n'
                '        elif "код" in low or "артикул" in low:\n            idx.setdefault("article", i)\n'
                '        elif "п/п" in low or low.strip() in ("№", "n"):\n            idx.setdefault("num", i)\n'
                '        elif "без" in low and "ндс" in low:\n            idx.setdefault("price_net", i)\n'
                '        elif "с учет" in low or ("ндс" in low and "без" not in low):\n'
                '            idx.setdefault("price_gross", i)\n'
                '    return idx\n'),
    },
    {
        "name": "tool_call_rejected",
        "spec": ('tool_call_rejected(text) -> bool. True, если в тексте ошибки есть "called a tool" '
                 'или "tool_use_failed" (без учёта регистра).'),
        "tests": (
            "assert tool_call_rejected('Tool choice is none, but model called a tool')\n"
            "assert tool_call_rejected('{\"error\":\"TOOL_USE_FAILED\"}')\n"
            "assert not tool_call_rejected('unauthorized')\n"),
        "ref": ('def tool_call_rejected(text):\n    low = str(text).lower()\n'
                '    return "called a tool" in low or "tool_use_failed" in low\n'),
    },
    {
        "name": "too_large",
        "spec": ('too_large(text) -> bool. True для "too large", "too_large" и "(413)".'),
        "tests": (
            "assert too_large('request too large')\n"
            "assert too_large('TOO_LARGE')\n"
            "assert too_large('HTTP (413)')\n"
            "assert not too_large('rate limit')\n"),
        "ref": ('def too_large(text):\n    low = str(text).lower()\n'
                '    return "too large" in low or "too_large" in low or "(413)" in low\n'),
    },
    {
        "name": "retry_after",
        "spec": ('retry_after(headers, body) -> float|None. Берёт заголовок retry-after, иначе ищет '
                 'в теле "retryDelay":"12s" и возвращает 12.0.'),
        "tests": (
            "assert retry_after({'retry-after': '30'}, '') == 30.0\n"
            "assert retry_after({}, '{\"retryDelay\":\"12s\"}') == 12.0\n"
            "assert retry_after({}, 'нет') is None\n"),
        "ref": ('import re\ndef retry_after(headers, body):\n    h = headers.get("retry-after")\n'
                '    if h:\n        try:\n            return float(h)\n        except ValueError:\n            pass\n'
                '    m = re.search(r\'"retryDelay"\\s*:\\s*"(\\d+(?:\\.\\d+)?)s"\', body)\n'
                '    return float(m.group(1)) if m else None\n'),
    },
    {
        "name": "normalize_article",
        "spec": ('normalize_article(s) -> str: верхний регистр, все виды дефисов (U+2010, U+2011, U+2013) '
                 'к обычному "-", убрать word joiner и пробелы внутри.'),
        "tests": (
            "assert normalize_article('mlt\\u2010ps\\u2060250') == 'MLT-PS250'\n"
            "assert normalize_article(' AL-16\\u20132p8s ') == 'AL-16-2P8S'\n"),
        "ref": ('def normalize_article(s):\n    t = str(s).replace("\\u2060", "")\n'
                '    for ch in ("\\u2010", "\\u2011", "\\u2013"):\n        t = t.replace(ch, "-")\n'
                '    return t.replace(" ", "").strip().upper()\n'),
    },
    {
        "name": "split_even",
        "spec": ('split_even(items, n) -> list[list]. Делит список на n максимально ровных частей, '
                 'сохраняя порядок; при n > len(items) пустые части не возвращаются.'),
        "tests": (
            "parts = split_even([1,2,3,4,5], 2)\n"
            "assert [x for p in parts for x in p] == [1,2,3,4,5]\n"
            "assert len(parts) == 2 and abs(len(parts[0]) - len(parts[1])) <= 1\n"
            "assert split_even([1,2], 5) == [[1], [2]]\n"),
        "ref": ('def split_even(items, n):\n    items = list(items)\n    n = max(1, min(n, len(items) or 1))\n'
                '    size, extra = divmod(len(items), n)\n    out, start = [], 0\n'
                '    for i in range(n):\n        end = start + size + (1 if i < extra else 0)\n'
                '        if end > start:\n            out.append(items[start:end])\n        start = end\n'
                '    return out\n'),
    },
    {
        "name": "plan_is_valid",
        "spec": ('plan_is_valid(tasks) -> bool. True, если задач 3–6, у каждой есть title/assignee/'
                 'deliverable, assignee из {analyst, cto, developer, qa, marketer}, seq уникальны, '
                 'все depends_on ссылаются на существующие seq и нет самозависимости.'),
        "tests": (
            "ok = [{'seq':1,'title':'a','assignee':'analyst','deliverable':'d','depends_on':[]},"
            "{'seq':2,'title':'b','assignee':'cto','deliverable':'d','depends_on':[1]},"
            "{'seq':3,'title':'c','assignee':'qa','deliverable':'d','depends_on':[2]}]\n"
            "assert plan_is_valid(ok)\n"
            "bad = [dict(t) for t in ok]; bad[1]['depends_on'] = [7]\n"
            "assert not plan_is_valid(bad)\n"
            "assert not plan_is_valid(ok[:2])\n"
            "bad2 = [dict(t) for t in ok]; bad2[0]['assignee'] = 'ceo'\n"
            "assert not plan_is_valid(bad2)\n"),
        "ref": ('ROLES = {"analyst", "cto", "developer", "qa", "marketer"}\n'
                'def plan_is_valid(tasks):\n    if not isinstance(tasks, list) or not 3 <= len(tasks) <= 6:\n'
                '        return False\n    seqs = [t.get("seq") for t in tasks]\n'
                '    if len(set(seqs)) != len(seqs) or not all(isinstance(s, int) for s in seqs):\n'
                '        return False\n    known = set(seqs)\n    for t in tasks:\n'
                '        if not str(t.get("title") or "").strip() or not str(t.get("deliverable") or "").strip():\n'
                '            return False\n        if t.get("assignee") not in ROLES:\n            return False\n'
                '        deps = t.get("depends_on")\n'
                '        if not isinstance(deps, list):\n            return False\n'
                '        if any(d not in known or d == t.get("seq") for d in deps):\n            return False\n'
                '    return True\n'),
    },
    {
        "name": "chunk_text",
        "spec": ('chunk_text(text, size) -> list[str]. Режет по границе абзаца (\\n\\n) или слова, '
                 'не превышая size; пустые куски не возвращает; склеенные куски дают исходный текст '
                 'без потери слов.'),
        "tests": (
            "t = 'a' * 10 + '\\n\\n' + 'b' * 10 + '\\n\\n' + 'c' * 10\n"
            "parts = chunk_text(t, 25)\n"
            "assert all(len(p) <= 25 for p in parts)\n"
            "assert ''.join(p.replace('\\n\\n','') for p in parts).replace(' ','') == t.replace('\\n\\n','').replace(' ','')\n"
            "assert chunk_text('', 10) == []\n"),
        "ref": ('def chunk_text(text, size):\n    text = str(text)\n    if not text.strip():\n        return []\n'
                '    out, buf = [], ""\n    for para in text.split("\\n\\n"):\n        piece = para if not buf else "\\n\\n" + para\n'
                '        if len(buf) + len(piece) <= size:\n            buf += piece\n            continue\n'
                '        if buf:\n            out.append(buf)\n        while len(para) > size:\n'
                '            cut = para.rfind(" ", 0, size) or size\n'
                '            out.append(para[:cut])\n            para = para[cut:].lstrip()\n'
                '        buf = para\n    if buf:\n        out.append(buf)\n    return out\n'),
    },
    {
        "name": "dedupe_keep_order",
        "spec": ('dedupe_keep_order(items) -> list: убирает повторы, сохраняя порядок; сравнение '
                 'без учёта регистра и лишних пробелов, но возвращается первое написание.'),
        "tests": (
            "assert dedupe_keep_order(['MLT-1', 'mlt-1 ', 'MLT-2']) == ['MLT-1', 'MLT-2']\n"
            "assert dedupe_keep_order([]) == []\n"
            "assert dedupe_keep_order([' a ', 'A', 'b']) == [' a ', 'b']\n"),
        "ref": ('def dedupe_keep_order(items):\n    seen, out = set(), []\n    for it in items:\n'
                '        key = " ".join(str(it).split()).lower()\n'
                '        if key in seen:\n            continue\n'
                '        seen.add(key)\n        out.append(it)\n    return out\n'),
    },
    {
        "name": "extract_python",
        "spec": ('extract_python(text) -> str: достаёт код из ```python-блока, иначе из ```-блока, '
                 'иначе возвращает текст как есть (без ```).'),
        "tests": (
            "assert extract_python('```python\\nprint(1)\\n```').strip() == 'print(1)'\n"
            "assert extract_python('```\\nx = 2\\n```').strip() == 'x = 2'\n"
            "assert extract_python('y = 3').strip() == 'y = 3'\n"),
        "ref": ('import re\ndef extract_python(text):\n    t = str(text)\n'
                '    m = re.search(r"```(?:python)?\\s*(.*?)```", t, flags=re.S)\n'
                '    return m.group(1) if m else t\n'),
    },
    {
        "name": "safe_int",
        "spec": ('safe_int(value, default) -> int. Принимает "1 352", "246,0", 12.0; при мусоре '
                 'возвращает default (не бросает исключение).'),
        "tests": (
            "assert safe_int('1 352', 0) == 1352\n"
            "assert safe_int('246,0', 0) == 246\n"
            "assert safe_int(12.9, 0) == 12\n"
            "assert safe_int('мусор', -1) == -1\n"
            "assert safe_int(None, 5) == 5\n"),
        "ref": ('def safe_int(value, default):\n    try:\n'
                '        text = str(value).replace("\\u00a0", "").replace(" ", "").replace(",", ".")\n'
                '        return int(float(text))\n    except (TypeError, ValueError):\n        return default\n'),
    },
]


def _grade_code(tests_src: str):
    def grade(text: str):
        # Модели заворачивают код в ```python; иногда внутри кода есть свои тройные кавычки,
        # поэтому пробуем и снятый блок, и текст целиком — проходит любой вариант.
        candidates = []
        for code in (extract_code(text), str(text or "")):
            if code.strip() and code not in candidates:
                candidates.append(code)
        if not candidates:
            return False, "нет кода"
        detail = ""
        for code in candidates:
            proc, err = _run_code(code, tests_src)
            if err:
                return False, err
            if proc.returncode == 0 and "JUDGE_OK" in proc.stdout:
                return True, "тесты прошли"
            line = (proc.stderr or "").strip().splitlines()
            detail = line[-1][:160] if line else f"код {proc.returncode}"
        return False, detail
    return grade


def _run_code(code: str, tests_src: str):
    program = code + "\n\n" + tests_src + "\nprint('JUDGE_OK')\n"
    try:
        with tempfile.TemporaryDirectory() as tmp:
            return subprocess.run(
                [sys.executable, "-I", "-c", program],
                capture_output=True, text=True, timeout=8, cwd=tmp,
                env={"PATH": "/usr/bin:/bin", "PYTHONIOENCODING": "utf-8"},
                preexec_fn=_limits,
            ), ""
    except subprocess.TimeoutExpired:
        return None, "таймаут исполнения"
    except Exception as e:  # noqa: BLE001 — стенд не должен падать из-за одной задачи
        return None, f"ошибка запуска: {type(e).__name__}"


def _limits():  # noqa: ANN001 — preexec_fn без аннотаций
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_CPU, (3, 3))
        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
    except Exception:  # noqa: BLE001 — на части систем лимиты недоступны
        pass


def extract_code(text: str) -> str:
    t = str(text or "")
    m = re.search(r"```(?:python)?\s*(.*?)```", t, flags=re.S)
    return (m.group(1) if m else t).strip()


def code_tasks() -> list[dict]:
    out = []
    for i, case in enumerate(CODE_CASES, 1):
        out.append({
            "id": f"code-{i:02d}",
            "category": "code",
            "tier": "code",
            "max_tokens": 1300,
            "system": ("Ты пишешь Python 3.9 без внешних библиотек, кроме стандартных. "
                       "Верни только код в одном блоке ```python, без пояснений. "
                       "Имя функции должно точно совпадать со спецификацией."),
            "user": f"Спецификация: {case['spec']}\n\nНапиши реализацию.",
            "grade": _grade_code(case["tests"]),
            "expected": case["name"],
            "ref": case["ref"],
            "tests": case["tests"],
        })
    return out


# ---------------------------------------------------------------- math (10)

MATH_CASES = [
    ("Прайс 12 000 ₽, себестоимость 0. Сколько выручки с 7 прайсов? Ответ — число рублей.",
     7 * 12000, 84000),
    ("Подписка 18 000 ₽/мес, 6 клиентов, 5 месяцев. Выручка? Число рублей.",
     6 * 18000 * 5, 540000),
    ("Пилот 3 000 ₽, конверсия 8% из 150 писем. Сколько пилотов и выручка? Ответ: выручка.",
     0.08 * 150 * 3000, 36000),
    ("Аудит 70 000 ₽, 12 часов работы, 2 часа на правки. Сколько стоит час? Число рублей.",
     70000 / 14, 5000),
    ("Подписка 20 000 ₽/мес, 12 клиентов. Годовая выручка? Число.",
     12 * 20000 * 12, 2880000),
    ("Себестоимость 0, цена 15 000 ₽, 4 продажи в месяц. Сколько за квартал? Число.",
     15000 * 4 * 3, 180000),
    ("Скидка 15% на 90 000 ₽ и доплата 8 000 ₽. Итог? Число.",
     90000 * 0.85 + 8000, 84500),
    ("Маржа 0, комиссия агентства 25% с 120 000 ₽. Сколько остаётся? Число.",
     120000 * 0.75, 90000),
    ("30 задач × 5 моделей = вызовов? Плюс 10% на повторы. Сколько вызовов? Число.",
     30 * 5 * 1.1, 165),
    ("Прайс 500 позиций, 2 минуты на позицию вручную. Сколько часов? Число.",
     500 * 2 / 60, 16.666666666666668),
]


def grade_math(expected: float):
    def grade(text: str):
        nums = re.findall(r"-?\d+(?:[.,]\d+)?", str(text).replace("\u00a0", " "))
        if not nums:
            return False, "нет числа"
        values = []
        for n in nums:
            try:
                values.append(float(n.replace(",", ".")))
            except ValueError:
                continue
        if not values:
            return False, "нет числа"
        best = min(values, key=lambda v: abs(v - expected))
        ok = abs(best - expected) <= max(1e-6, abs(expected) * 1e-6)
        return ok, f"ближайшее {best} (ждали {expected})"
    return grade


def math_tasks() -> list[dict]:
    out = []
    for i, (question, expected, _) in enumerate(MATH_CASES, 1):
        out.append({
            "id": f"math-{i:02d}",
            "category": "math",
            "tier": "strong",
            "max_tokens": 600,
            "system": "Считай аккуратно. Верни только итоговое число без пояснений и без единиц.",
            "user": question,
            "grade": grade_math(expected),
            "expected": expected,
        })
    return out


# ---------------------------------------------------------------- сборка

def build() -> list[dict]:
    tasks = plan_tasks() + extract_tasks() + route_tasks() + qa_tasks() + code_tasks() + math_tasks()
    ids = [t["id"] for t in tasks]
    if len(set(ids)) != len(ids):
        raise SystemExit("дубли id в наборе")
    return tasks


if __name__ == "__main__":
    suite = build()
    from collections import Counter
    print(len(suite), dict(Counter(t["category"] for t in suite)))
