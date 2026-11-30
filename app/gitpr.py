"""Публикация изменений платформы в GitHub: ветка + pull request.

Агенты правят копию кода и собирают патч. Здесь этот патч превращается в
настоящую ветку и PR — без git в контейнере и без доступа к секретам у агентов.

Настройка только через переменные окружения:
* GITHUB_TOKEN — fine-grained PAT: Contents: read/write, Pull requests: read/write,
  только на этот репозиторий;
* GITHUB_REPO — owner/name;
* GITHUB_BASE_BRANCH — обычно main.

Если токен не задан, PR просто не создаётся: патч остаётся файлом проекта.
"""
from __future__ import annotations

import base64
import logging
from pathlib import Path
from typing import Optional
from urllib.parse import quote

import httpx

from . import config

log = logging.getLogger("gitpr")
API = "https://api.github.com"
MAX_FILES = 40
MAX_FILE_BYTES = 900_000  # ограничение Contents API на файл в JSON-запросе


def configured() -> bool:
    return bool(config.GITHUB_TOKEN and config.GITHUB_REPO)


def missing() -> list[str]:
    need = {"GITHUB_TOKEN": config.GITHUB_TOKEN, "GITHUB_REPO": config.GITHUB_REPO}
    return [k for k, v in need.items() if not v]


def status() -> dict:
    return {"enabled": configured(), "repo": config.GITHUB_REPO,
            "base": config.GITHUB_BASE_BRANCH, "missing": missing()}


def _headers() -> dict:
    return {"Authorization": f"Bearer {config.GITHUB_TOKEN}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"}


async def _branch_head(client: httpx.AsyncClient, repo: str, branch: str) -> str:
    r = await client.get(f"{API}/repos/{repo}/git/ref/heads/{quote(branch, safe='')}",
                         headers=_headers())
    if r.status_code == 404:
        raise RuntimeError(f"ветка {branch} не найдена в {repo}")
    r.raise_for_status()
    return str(r.json()["object"]["sha"])


async def _reset_branch(client: httpx.AsyncClient, repo: str, branch: str, sha: str) -> None:
    """Пересоздаёт ветку от актуального основания, чтобы PR был чистым."""
    await client.delete(f"{API}/repos/{repo}/git/refs/heads/{quote(branch, safe='')}",
                        headers=_headers())
    r = await client.post(f"{API}/repos/{repo}/git/refs", headers=_headers(),
                          json={"ref": f"refs/heads/{branch}", "sha": sha})
    r.raise_for_status()


async def _file_sha(client: httpx.AsyncClient, repo: str, branch: str, path: str) -> Optional[str]:
    r = await client.get(f"{API}/repos/{repo}/contents/{quote(path, safe='/')}",
                         params={"ref": branch}, headers=_headers())
    if r.status_code == 404:
        return None
    r.raise_for_status()
    data = r.json()
    return str(data.get("sha") or "") or None


async def _put_file(client: httpx.AsyncClient, repo: str, branch: str, path: str,
                    data: bytes, message: str) -> None:
    body = {"message": message, "branch": branch,
            "content": base64.b64encode(data).decode("ascii")}
    sha = await _file_sha(client, repo, branch, path)
    if sha:
        body["sha"] = sha
    r = await client.put(f"{API}/repos/{repo}/contents/{quote(path, safe='/')}",
                         headers=_headers(), json=body)
    r.raise_for_status()


async def _delete_file(client: httpx.AsyncClient, repo: str, branch: str, path: str,
                       message: str) -> None:
    sha = await _file_sha(client, repo, branch, path)
    if not sha:
        return
    # httpx.delete() не принимает json — тело передаём через request()
    r = await client.request("DELETE", f"{API}/repos/{repo}/contents/{quote(path, safe='/')}",
                             headers=_headers(),
                             json={"message": message, "branch": branch, "sha": sha})
    r.raise_for_status()


async def _existing_pr(client: httpx.AsyncClient, repo: str, branch: str) -> Optional[dict]:
    owner = repo.split("/")[0]
    r = await client.get(f"{API}/repos/{repo}/pulls",
                         params={"state": "open", "head": f"{owner}:{branch}"}, headers=_headers())
    if r.status_code != 200:
        return None
    items = r.json() or []
    return items[0] if items else None


async def open_pr(pid: int, title: str, changed: list[dict], work: Optional[Path] = None,
                  client: Optional[httpx.AsyncClient] = None) -> dict:
    """Создаёт ветку ai/project-<pid>, коммитит файлы и открывает PR."""
    if not configured():
        return {"status": "disabled", "message": "PR не настроен: " + ", ".join(missing())}
    if not changed:
        return {"status": "empty", "message": "нет изменённых файлов"}

    from . import selfdev
    work = work or selfdev.work_dir()
    repo = config.GITHUB_REPO
    base = config.GITHUB_BASE_BRANCH
    branch = f"ai/project-{pid}"
    message = f"{title or 'Улучшение платформы'} (проект #{pid})"[:200]

    own_client = client is None
    client = client or httpx.AsyncClient(timeout=45, follow_redirects=True)
    try:
        base_sha = await _branch_head(client, repo, base)
        await _reset_branch(client, repo, branch, base_sha)

        committed, skipped = [], []
        for item in changed[:MAX_FILES]:
            path, state = item.get("path", ""), item.get("status", "modified")
            if not path:
                continue
            if state == "deleted":
                await _delete_file(client, repo, branch, path, message)
                committed.append(path)
                continue
            target = work / path
            if not target.is_file():
                skipped.append(path)
                continue
            data = target.read_bytes()
            if len(data) > MAX_FILE_BYTES:
                skipped.append(f"{path} (>900 КБ)")
                continue
            await _put_file(client, repo, branch, path, data, message)
            committed.append(path)

        body_lines = [f"Автоматический PR по проекту #{pid} платформы AI-Company.", "",
                      "**Изменённые файлы:**", ""]
        stats = {c["path"]: c for c in changed}
        for p in committed:
            c = stats.get(p)
            suffix = f" (+{c['added']}/-{c['removed']})" if c else ""
            body_lines.append(f"- `{p}`{suffix}")
        if skipped:
            body_lines += ["", "Пропущено: " + ", ".join(skipped)]
        body_lines += ["", "Проверьте дифф и прогоните CI перед мержем."]

        r = await client.post(f"{API}/repos/{repo}/pulls", headers=_headers(), json={
            "title": message, "head": branch, "base": base, "body": "\n".join(body_lines)})
        if r.status_code == 422:
            existing = await _existing_pr(client, repo, branch)
            if existing:
                return {"status": "exists", "branch": branch,
                        "url": existing.get("html_url", ""), "number": existing.get("number"),
                        "message": "PR уже открыт — обновлён веткой"}
        if r.status_code >= 400:
            raise RuntimeError(f"GitHub отклонил PR: {r.status_code} {r.text[:300]}")
        pr = r.json()
        return {"status": "created", "branch": branch, "url": pr.get("html_url", ""),
                "number": pr.get("number"), "files": len(committed),
                "skipped": skipped, "message": f"PR #{pr.get('number')} создан"}
    finally:
        if own_client:
            await client.aclose()
