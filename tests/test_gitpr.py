"""PR-цикл на подменённом GitHub API: ветка, коммит файлов, PR и повторный PR."""
from __future__ import annotations

import asyncio
import base64
import json
import shutil
import sys
import tempfile
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import config, gitpr  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="ai-company-gitpr-"))
WORK = TMP / "repo"
(WORK / "app").mkdir(parents=True)
(WORK / "app" / "x.py").write_text("x = 2\nprint(x)\n", encoding="utf-8")
(WORK / "app" / "new.py").write_text("y = 3\n", encoding="utf-8")


class FakeGitHub:
    def __init__(self, pr_status: int = 201, existing_pr: bool = False) -> None:
        self.pr_status = pr_status
        self.existing_pr = existing_pr
        self.refs: list[dict] = []
        self.deleted_refs: list[str] = []
        self.puts: dict[str, dict] = {}
        self.deleted_files: list[str] = []
        self.prs: list[dict] = []
        self.existing_contents = {"app/x.py", "app/old.py"}

    def handler(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        if method == "GET" and path == "/repos/o/r/git/ref/heads/main":
            return httpx.Response(200, json={"object": {"sha": "base-sha"}})
        if method == "DELETE" and path.startswith("/repos/o/r/git/refs/heads/"):
            self.deleted_refs.append(path)
            return httpx.Response(204)
        if method == "POST" and path == "/repos/o/r/git/refs":
            self.refs.append(json.loads(request.content))
            return httpx.Response(201, json={})
        if path.startswith("/repos/o/r/contents/"):
            rel = path[len("/repos/o/r/contents/"):]
            if method == "GET":
                if rel in self.existing_contents:
                    return httpx.Response(200, json={"sha": "old-sha"})
                return httpx.Response(404, json={"message": "Not Found"})
            if method == "PUT":
                self.puts[rel] = json.loads(request.content)
                return httpx.Response(201, json={"content": {"path": rel}})
            if method == "DELETE":
                self.deleted_files.append(rel)
                return httpx.Response(200, json={})
        if method == "GET" and path == "/repos/o/r/pulls":
            items = [{"html_url": "https://github.com/o/r/pull/3", "number": 3}] if self.existing_pr else []
            return httpx.Response(200, json=items)
        if method == "POST" and path == "/repos/o/r/pulls":
            self.prs.append(json.loads(request.content))
            if self.pr_status >= 400:
                return httpx.Response(self.pr_status, json={
                    "message": "A pull request already exists for o:ai/project-5."})
            return httpx.Response(201, json={"html_url": "https://github.com/o/r/pull/7", "number": 7})
        return httpx.Response(404, json={"path": path})

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))


CHANGED = [
    {"path": "app/x.py", "status": "modified", "added": 2, "removed": 1},
    {"path": "app/new.py", "status": "added", "added": 1, "removed": 0},
    {"path": "app/old.py", "status": "deleted", "added": 0, "removed": 4},
]


def set_config(token: str = "ghp_test", repo: str = "o/r", base: str = "main") -> None:
    config.GITHUB_TOKEN, config.GITHUB_REPO, config.GITHUB_BASE_BRANCH = token, repo, base


async def created_case() -> None:
    set_config()
    fake = FakeGitHub()
    async with fake.client() as client:
        res = await gitpr.open_pr(5, "Проверка моделей", CHANGED, work=WORK, client=client)
    assert res["status"] == "created", res
    assert res["url"] == "https://github.com/o/r/pull/7", res
    assert fake.refs[0]["ref"] == "refs/heads/ai/project-5", fake.refs
    assert fake.refs[0]["sha"] == "base-sha"
    assert fake.deleted_refs, "ветка должна пересоздаваться"
    assert fake.puts["app/x.py"]["sha"] == "old-sha", fake.puts["app/x.py"]
    assert "sha" not in fake.puts["app/new.py"], fake.puts["app/new.py"]
    assert base64.b64decode(fake.puts["app/x.py"]["content"]).decode() == "x = 2\nprint(x)\n"
    assert fake.deleted_files == ["app/old.py"], fake.deleted_files
    pr = fake.prs[0]
    assert pr["head"] == "ai/project-5" and pr["base"] == "main", pr
    assert "app/new.py" in pr["body"] and "app/x.py" in pr["body"], pr["body"]
    print("PR: ветка, коммит, удаление файла и тело PR — OK")


async def existing_case() -> None:
    set_config()
    fake = FakeGitHub(pr_status=422, existing_pr=True)
    async with fake.client() as client:
        res = await gitpr.open_pr(5, "Повтор", CHANGED, work=WORK, client=client)
    assert res["status"] == "exists", res
    assert res["url"] == "https://github.com/o/r/pull/3", res
    print("PR: при уже открытом PR возвращается существующий — OK")


def disabled_case() -> None:
    set_config(token="", repo="o/r")
    try:
        assert gitpr.configured() is False
        assert "GITHUB_TOKEN" in gitpr.missing()
        res = asyncio.run(gitpr.open_pr(5, "Без токена", CHANGED, work=WORK))
        assert res["status"] == "disabled", res
    finally:
        set_config()
    print("PR: без токена выключен и ничего не отправляет — OK")


def main() -> None:
    asyncio.run(created_case())
    asyncio.run(existing_case())
    disabled_case()
    print("gitpr: все проверки пройдены")


if __name__ == "__main__":
    try:
        main()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
