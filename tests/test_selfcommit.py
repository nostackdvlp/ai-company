"""Само-коммит изменений платформы: локальный git и GitHub API.

Проверяем, что коммит берёт только файлы проекта (чужие незакоммиченные правки не
уезжают вместе с ним) и что путь без git собирает корректный коммит через GitHub.
"""
from __future__ import annotations

import asyncio
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=str(repo), check=True,
                          capture_output=True, text=True).stdout.strip()


def test_git_commit_only_project_files() -> None:
    from app import config, selfcommit

    root = Path(tempfile.mkdtemp(prefix="ai-company-commit-"))
    (root / "app").mkdir()
    (root / "app" / "page.html").write_text("old\n", encoding="utf-8")
    (root / "notes.txt").write_text("base\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "config", "user.name", "test")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    # чужая незакоммиченная правка — её в коммит быть не должно
    (root / "notes.txt").write_text("чужое\n", encoding="utf-8")

    config.GIT_REPO_DIR = str(root)
    config.COMMIT_AUTHOR_NAME = "AI-компания"
    config.COMMIT_AUTHOR_EMAIL = "ai@example.com"
    res = asyncio.run(selfcommit._commit_git(  # noqa: SLF001
        root, {"app/page.html": "new\n"}, [], "Проект #1: тест"))
    assert res["status"] == "committed", res
    assert res["files"] == ["app/page.html"], res
    changed = _git(root, "show", "--name-only", "--format=", "HEAD").split()
    assert changed == ["app/page.html"], changed
    # чужая правка на месте и не в коммите
    assert (root / "notes.txt").read_text(encoding="utf-8") == "чужое\n"
    assert _git(root, "status", "--porcelain").strip() == "M notes.txt"


class _Resp:
    def __init__(self, code: int, data: dict):
        self.status_code = code
        self._data = data
        self.text = str(data)

    def json(self) -> dict:
        return self._data


class _FakeGitHub:
    """Записывает запросы и отдаёт минимально правдоподобные ответы Git Data API."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def request(self, method: str, url: str, headers=None, **kw) -> _Resp:
        self.calls.append((method, url))
        if url.endswith("/git/ref/heads/main"):
            return _Resp(200, {"object": {"sha": "base1"}})
        if url.endswith("/git/commits/base1"):
            return _Resp(200, {"tree": {"sha": "tree1"}})
        if url.endswith("/git/blobs"):
            return _Resp(201, {"sha": f"blob{len(self.calls)}"})
        if url.endswith("/git/trees"):
            payload = kw["json"]
            assert payload["base_tree"] == "tree1", payload
            assert payload["tree"][0]["path"] == "app/page.html", payload
            return _Resp(201, {"sha": "tree2"})
        if url.endswith("/git/commits"):
            payload = kw["json"]
            assert payload["parents"] == ["base1"], payload
            assert payload["tree"] == "tree2", payload
            return _Resp(201, {"sha": "c0ffee1234567"})
        if url.endswith("/git/refs"):
            payload = kw["json"]
            assert payload["ref"] == "refs/heads/ai/auto/7", payload
            return _Resp(201, {"ref": payload["ref"]})
        raise AssertionError(f"неожиданный запрос: {method} {url}")

    async def get(self, url: str, headers=None) -> _Resp:
        self.calls.append(("GET", url))
        return _Resp(404, {})

    async def aclose(self) -> None:
        return None


def test_github_commit_creates_branch() -> None:
    from app import config, selfcommit

    config.GITHUB_REPO = "owner/repo"
    config.GITHUB_BASE_BRANCH = "main"
    client = _FakeGitHub()
    res = asyncio.run(selfcommit._commit_github(  # noqa: SLF001
        {"app/page.html": "new\n"}, [], "Проект #7: тест", "ai/auto/7", client=client))
    assert res["status"] == "committed", res
    assert res["branch"] == "ai/auto/7"
    assert res["commit"] == "c0ffee1"
    methods = [c[0] for c in client.calls]
    assert "POST" in methods and "PATCH" not in methods, methods
    assert any(url.endswith("/git/refs") for _, url in client.calls), client.calls


def main() -> None:
    test_git_commit_only_project_files()
    test_github_commit_creates_branch()
    print("self-commit: OK — локальный git и ветка через GitHub")


if __name__ == "__main__":
    main()
