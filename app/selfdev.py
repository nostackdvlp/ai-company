"""Доступ агентов к исходному коду самой платформы.

Агенты не трогают работающую копию приложения: они работают с отдельной копией
в рабочей папке (`WORKSPACE_DIR/_platform/repo`), а в конце проекта собирается
унифицированный патч. Применить его можно `git apply PLATFORM.patch` и перезапуском
сервиса — так неудачная правка не может уронить прод.

Безопасность:
* только текстовые файлы с разрешёнными расширениями;
* запрещены `.env`, ключи, база, `.git`, папка workspace и всё, что вне копии;
* ограничен размер записи; чтение отдаётся порциями, чтобы не раздувать контекст.
"""
from __future__ import annotations

import difflib
import logging
import shutil
from pathlib import Path

from . import config

log = logging.getLogger("selfdev")

# Проекты с этой пометкой получают доступ к коду платформы.
TAG = "[платформа] "
TOOLS = ("code_list", "code_read", "code_write", "code_edit", "code_diff")

TEXT_EXT = {
    ".py", ".html", ".htm", ".js", ".css", ".md", ".yaml", ".yml", ".json", ".txt",
    ".toml", ".sh", ".cfg", ".ini", ".sql", ".example", ".env.example",
}
ALLOW_NAMES = {"Dockerfile", "Makefile", "Procfile", "requirements.txt", "render.yaml"}
SKIP_DIRS = {
    ".git", ".venv", "venv", "__pycache__", "node_modules", ".pytest_cache", ".mypy_cache",
    "workspace", "data", "backups", "dist", "build", ".freebuff", ".idea", ".vscode",
}
SKIP_NAMES = {".env", "company.db", "providers.json", ".DS_Store"}
MAX_READ = 60_000  # символов за одно чтение


def is_platform(goal: str) -> bool:
    return str(goal or "").lstrip().startswith(TAG.strip())


def base_dir() -> Path:
    return Path(config.WORKSPACE_DIR) / "_platform"


def work_dir() -> Path:
    return base_dir() / "repo"


def orig_dir() -> Path:
    return base_dir() / "orig"


def source_root() -> Path:
    """Откуда берём исходники: SELFDEV_SOURCE или папка приложения (в Docker это /app)."""
    src = (config.SELFDEV_SOURCE or "").strip()
    return Path(src).resolve() if src else Path(__file__).resolve().parent.parent


def _ignore(directory, names):
    skip = set()
    here = Path(directory).resolve()
    workspace = Path(config.WORKSPACE_DIR).resolve()
    base = base_dir().resolve()
    for n in names:
        p = here / n
        try:
            rp = p.resolve()
        except OSError:
            skip.add(n)
            continue
        if n in SKIP_DIRS or n in SKIP_NAMES or n.endswith((".db", ".db-wal", ".db-shm", ".zip", ".patch", ".pyc")):
            skip.add(n)
        elif rp == workspace or rp == base or base in rp.parents or workspace in rp.parents:
            skip.add(n)
    return skip


def ensure_copy(force: bool = False) -> None:
    """Готовит копию исходников и её эталон для диффа. Повторно — почти бесплатно."""
    work, orig = work_dir(), orig_dir()
    if not force and work.is_dir() and orig.is_dir() and any(work.iterdir()):
        return
    src = source_root()
    if not (src / "app").is_dir():
        raise RuntimeError(f"не найден исходный код платформы: {src}")
    shutil.rmtree(base_dir(), ignore_errors=True)
    shutil.copytree(src, work, ignore=_ignore, dirs_exist_ok=True)
    shutil.copytree(work, orig, dirs_exist_ok=True)
    log.info("копия исходников платформы готова: %s", work)


def _allowed(rel: str) -> bool:
    name = Path(rel).name
    if name in SKIP_NAMES or rel.startswith("."):
        return False
    ext = Path(rel).suffix.lower()
    return ext in TEXT_EXT or name in ALLOW_NAMES


def _clean(path: str) -> str:
    """Проверяет относительный путь и возвращает его в нормальном виде."""
    raw = str(path or "").replace("\\", "/").strip()
    if not raw or raw.startswith("/") or raw.startswith("~"):
        raise ValueError("нужен относительный путь внутри репозитория, например app/tools.py")
    parts = [x for x in raw.split("/") if x not in ("", ".")]
    if any(x == ".." for x in parts):
        raise ValueError("путь не должен выходить за пределы репозитория")
    if any(x in SKIP_DIRS for x in parts[:-1]) or parts[-1] in SKIP_NAMES:
        raise ValueError("этот файл или папка закрыты для изменений")
    rel = "/".join(parts)
    if not _allowed(rel):
        raise ValueError("можно менять только текстовые файлы кода (.py, .html, .js, .css, .md, .yaml, .json и подобные)")
    return rel


def _all(root: Path) -> dict[str, Path]:
    out: dict[str, Path] = {}
    if not root.is_dir():
        return out
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if rel.split("/")[0] in SKIP_DIRS:
            continue
        if any(part in SKIP_DIRS for part in rel.split("/")[:-1]):
            continue
        out[rel] = p
    return out


def _text(path: Path | None) -> str:
    if path is None:
        return ""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def list_files() -> list[str]:
    ensure_copy()
    files = [rel for rel in _all(work_dir())
             if _allowed(rel) and not rel.endswith((".png", ".jpg", ".jpeg", ".ico", ".woff", ".woff2"))]
    return sorted(files)


def file_tree(limit: int = 400) -> str:
    files = list_files()
    lines = files[:limit]
    if len(files) > limit:
        lines.append(f"… ещё {len(files) - limit} файлов (используйте code_list)")
    return "\n".join(lines)


def read_file(path: str) -> str:
    ensure_copy()
    rel = _clean(path)
    target = work_dir() / rel
    if not target.is_file():
        raise ValueError(f"файла {rel} нет в репозитории")
    text = _text(target)
    if len(text) > MAX_READ:
        text = text[:MAX_READ] + f"\n…(файл длиннее {MAX_READ} символов, показано начало)"
    return f"--- {rel} ---\n{text}"


def apply_edit(text: str, old: str, new: str, count: int = 1) -> str:
    """Точечная замена фрагмента — основной способ править большие файлы.

    Перезапись файла целиком на 45 КБ требует нескольких ответов модели и легко
    ломается; замена одного фрагмента — один короткий ответ и точное изменение.
    """
    if not old:
        raise ValueError("нужен фрагмент old — что именно заменить (скопируй его из code_read)")
    found = text.count(old)
    if found == 0:
        raise ValueError("фрагмент old не найден дословно: скопируй его из code_read вместе с отступами")
    if found > 1 and count < 2:
        raise ValueError(f"фрагмент встречается {found} раз — добавь соседние строки, "
                         f"чтобы он стал уникальным")
    return text.replace(old, new, count)


def edit_file(path: str, old: str, new: str, count: int = 1) -> str:
    """Заменяет фрагмент файла платформы, не переписывая его целиком."""
    ensure_copy()
    rel = _clean(path)
    target = work_dir() / rel
    root = work_dir().resolve()
    if not target.is_file():
        raise ValueError(f"файла {rel} нет в репозитории")
    if root not in target.resolve().parents and target.resolve() != root:
        raise ValueError("путь выходит за пределы репозитория")
    page = page_error(str(new))
    if page:
        raise ValueError(page)
    updated = apply_edit(_text(target), str(old), str(new), max(1, int(count or 1)))
    target.write_text(updated, encoding="utf-8")
    lines = updated.count("\n") + 1
    return f"Изменён {rel}: заменён фрагмент, теперь {lines} строк"


def page_error(content: str) -> str:
    """Почему фрагмент слишком велик для одного ответа (пустая строка — можно).

    Ответ модели ограничен и по времени, и по токенам: большой файл одним куском
    обрывается на полуслове, JSON не закрывается, и вся работа части задачи теряется.
    Поэтому большой файл пишется страницами через mode="append".
    """
    limit = max(1000, int(config.SELFDEV_PAGE_CHARS))
    if len(content) <= limit:
        return ""
    return (f"фрагмент {len(content)} символов — больше лимита одного ответа ({limit}). "
            f"Ничего не потеряно: запиши файл страницами — первый кусок до {limit} символов "
            f"обычным вызовом, следующие с mode=\"append\", продолжая текст с места обрыва, "
            f"пока файл не закончится. Один вызов — одна страница.")


def write_file(path: str, content: str, mode: str = "overwrite") -> str:
    """mode="overwrite" — весь файл, mode="append" — дописать в конец (для больших файлов частями)."""
    ensure_copy()
    rel = _clean(path)
    if not isinstance(content, str) or not content.strip():
        raise ValueError("нужен текст файла в поле content (или path и mode=append для дописывания)")
    mode = (mode or "overwrite").strip().lower()
    if mode not in ("overwrite", "append"):
        raise ValueError("mode бывает только overwrite или append")
    limit = max(1, config.SELFDEV_MAX_FILE_KB) * 1024
    if len(content) > limit:
        raise ValueError(f"фрагмент больше {config.SELFDEV_MAX_FILE_KB} КБ — разделите правку")
    page = page_error(content)
    if page:
        raise ValueError(page)
    target = work_dir() / rel
    root = work_dir().resolve()
    if root not in target.resolve().parents and target.resolve() != root:
        raise ValueError("путь выходит за пределы репозитория")
    target.parent.mkdir(parents=True, exist_ok=True)
    if mode == "append":
        with target.open("a", encoding="utf-8") as fh:
            fh.write(content)
        return f"Дописано в {rel} ({len(content)} символов, теперь {target.stat().st_size} байт)"
    target.write_text(content, encoding="utf-8")
    return f"Записан {rel} ({len(content)} символов)"


def _diff(rel: str, old: str, new: str, context: int = 2) -> str:
    return "".join(difflib.unified_diff(
        old.splitlines(True), new.splitlines(True),
        fromfile=f"a/{rel}", tofile=f"b/{rel}", n=context))


def changed_files() -> list[dict]:
    ensure_copy()
    old_all, new_all = _all(orig_dir()), _all(work_dir())
    out = []
    for rel in sorted(set(old_all) | set(new_all)):
        old = _text(old_all.get(rel))
        new = _text(new_all.get(rel))
        if old == new:
            continue
        added = removed = 0
        for line in difflib.unified_diff(old.splitlines(), new.splitlines(), n=0, lineterm=""):
            if line.startswith("+") and not line.startswith("+++"):
                added += 1
            elif line.startswith("-") and not line.startswith("---"):
                removed += 1
        status = "added" if rel not in old_all else ("deleted" if rel not in new_all else "modified")
        out.append({"path": rel, "added": added, "removed": removed, "status": status})
    return out


def changed_content() -> tuple[dict[str, str], list[str]]:
    """Содержимое изменённых (и список удалённых) файлов копии — для коммита."""
    ensure_copy()
    old_all, new_all = _all(orig_dir()), _all(work_dir())
    files: dict[str, str] = {}
    deleted: list[str] = []
    for rel in sorted(set(old_all) | set(new_all)):
        old, new = _text(old_all.get(rel)), _text(new_all.get(rel))
        if old == new:
            continue
        if rel not in new_all:
            deleted.append(rel)
        else:
            files[rel] = new
    return files, deleted


def diff_text(limit: int = 40_000) -> str:
    ensure_copy()
    old_all, new_all = _all(orig_dir()), _all(work_dir())
    parts, used = [], 0
    for rel in sorted(set(old_all) | set(new_all)):
        old, new = _text(old_all.get(rel)), _text(new_all.get(rel))
        if old == new:
            continue
        chunk = _diff(rel, old, new)
        if not chunk:
            continue
        if used + len(chunk) > limit:
            parts.append(f"…(патч сокращён: изменения есть ещё в {len(changed_files())} файлах)")
            break
        parts.append(chunk)
        used += len(chunk)
    return "\n".join(parts)


def reset_changes() -> None:
    """Возвращает копию к состоянию исходников (эталон остаётся прежним)."""
    work, orig = work_dir(), orig_dir()
    if not orig.is_dir():
        return
    shutil.rmtree(work, ignore_errors=True)
    shutil.copytree(orig, work, dirs_exist_ok=True)
