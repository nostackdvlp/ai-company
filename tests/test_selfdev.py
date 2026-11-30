"""Проверка доступа агентов к коду платформы — на временной копии, без сети и ключей."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="ai-company-selfdev-"))
SRC = TMP / "src"
(SRC / "app").mkdir(parents=True)
(SRC / "app" / "demo.py").write_text("x = 1\n", encoding="utf-8")
(SRC / "app" / "static").mkdir()
(SRC / "app" / "static" / "index.html").write_text("<h1>ok</h1>\n", encoding="utf-8")
(SRC / "Dockerfile").write_text("FROM python:3.12-slim\n", encoding="utf-8")
(SRC / ".env").write_text("SECRET=1\n", encoding="utf-8")
(SRC / "company.db").write_text("binary", encoding="utf-8")

os.environ["WORKSPACE_DIR"] = str(TMP / "workspace")
os.environ["SELFDEV_SOURCE"] = str(SRC)
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{TMP / 'test.db'}"
os.environ["LLM_MOCK"] = "1"


def main() -> None:
    from app import selfdev

    assert selfdev.is_platform(selfdev.TAG + "добавь провайдера")
    assert not selfdev.is_platform("обычная цель проекта")

    files = selfdev.list_files()
    assert "app/demo.py" in files, files
    assert "Dockerfile" in files, files
    assert not any(f.endswith(".db") or f == ".env" for f in files), files

    assert "x = 1" in selfdev.read_file("app/demo.py")
    assert selfdev.read_file("app/demo.py").startswith("--- app/demo.py ---")

    selfdev.write_file("app/demo.py", "x = 2\nprint(x)\n")
    selfdev.write_file("app/new.py", "y = 3\n")
    selfdev.write_file("app/chunk.py", "a = 1\n")
    selfdev.write_file("app/chunk.py", "b = 2\n", mode="append")
    assert "a = 1\nb = 2" in selfdev.read_file("app/chunk.py"), selfdev.read_file("app/chunk.py")
    changed = {c["path"]: c for c in selfdev.changed_files()}
    assert changed["app/demo.py"]["added"] == 2, changed
    assert changed["app/new.py"]["status"] == "added", changed
    assert "app/chunk.py" in changed, changed
    try:
        selfdev.write_file("app/new.py", "z = 1\n", mode="replace")
        raise AssertionError("неизвестный mode должен быть запрещён")
    except ValueError:
        pass
    assert "y = 3" in selfdev.read_file("app/new.py")

    patch = selfdev.diff_text()
    assert "--- a/app/demo.py" in patch and "+++ b/app/new.py" in patch, patch[:400]

    for bad in ("../etc/passwd", "/etc/passwd", ".env", "app/../../x.py", "app/demo.exe"):
        try:
            selfdev.write_file(bad, "hack")
        except ValueError:
            continue
        raise AssertionError(f"путь должен быть запрещён: {bad}")

    selfdev.reset_changes()
    assert selfdev.changed_files() == [], selfdev.changed_files()
    assert "x = 1" in selfdev.read_file("app/demo.py")

    print("selfdev: OK — копия, чтение, запись, дифф и запреты работают")


if __name__ == "__main__":
    try:
        main()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
