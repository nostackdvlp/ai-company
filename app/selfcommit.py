"""Самостоятельный коммит изменений платформы.

Владельцу не нужно вручную переносить PLATFORM.patch в репозиторий: после проекта
по платформе команда сама фиксирует свои изменения.

Два пути:
* локальный git-чекаут (GIT_REPO_DIR или папка приложения) — файлы копируются в репозиторий,
  затем git add и git commit только по этим файлам; чужие незакоммиченные правки не попадают
  в коммит. Этот путь работает при локальном запуске платформы;
* GitHub без git в контейнере (нужен GITHUB_TOKEN с Contents: read/write) — через Git Data API:
  blobs → tree → commit → ref. По умолчанию коммит уходит в ветку ai/auto/<номер>, чтобы не
  запускать деплой без решения владельца; GITHUB_COMMIT_BRANCH=main — сразу в основную ветку
  (на Render это и есть деплой).

Секреты и данные не коммитятся: берутся только изменённые файлы копии кода платформы.
"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Optional

import httpx

from . import config, gitpr, selfdev

log = logging.getLogger("selfcommit")
API = "https://api.github.com"


def _git_repo() -> Optional[Path]:
    """Каталог с настоящим git-репозиторием, если он есть."""
    base = Path(config.GIT_REPO_DIR).expanduser().resolve() if config.GIT_REPO_DIR \
        else Path(__file__).resolve().parent.parent
    return base if (base / ".git").exists() else None


def configured() -> bool:
    return bool(_git_repo() or gitpr.configured())


def status() -> dict:
    repo = _git_repo()
    mode = "git" if repo else ("github" if gitpr.configured() else "none")
    return {
        "enabled": mode != "none",
        "mode": mode,
        "auto": config.AUTO_COMMIT_PLATFORM,
        "repo": str(repo) if repo else config.GITHUB_REPO,
        "branch": config.GITHUB_COMMIT_BRANCH or "ai/auto/<номер проекта>",
        "missing": [] if repo else gitpr.missing(),
    }


def _message(pid: int, title: str, files: list[str], deleted: list[str]) -> str:
    head = f"Проект #{pid}: {title}".strip().rstrip(":")
    lines = [head, "", "Изменения, подготовленные ИИ-командой платформы:"]
    lines += [f"- {name}" for name in files[:20]]
    if len(files) > 20:
        lines.append(f"- … ещё {len(files) - 20} файлов")
    lines += [f"- удалён {name}" for name in deleted[:10]]
    return "\n".join(lines)


def _safe_target(root: Path, rel: str) -> Path:
    target = (root / selfdev._clean(rel)).resolve()  # noqa: SLF001 — общая защита путей
    if root not in target.parents and target != root:
        raise ValueError(f"путь вне репозитория: {rel}")
    return target


async def _commit_git(repo: Path, files: dict[str, str], deleted: list[str], message: str) -> dict:
    """Коммит в локальный чекаут: только перечисленные файлы, чужие правки не трогаются."""
    root = repo.resolve()
    written: list[str] = []
    for rel, text in files.items():
        target = _safe_target(root, rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        written.append(str(target.relative_to(root)))
    for rel in deleted:
        target = _safe_target(root, rel)
        if target.is_file():
            target.unlink()
            written.append(str(target.relative_to(root)))
    if not written:
        return {"status": "empty", "message": "изменений нет"}

    async def run(*args: str) -> str:
        proc = await asyncio.create_subprocess_exec(
            *args, cwd=str(root),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        out, _ = await proc.communicate()
        text = out.decode("utf-8", "replace").strip()
        if proc.returncode != 0:
            raise RuntimeError(f"{' '.join(args[:3])}: {text[:300]}")
        return text

    await run("git", "add", "--", *written)
    identity = ["-c", f"user.name={config.COMMIT_AUTHOR_NAME}",
                "-c", f"user.email={config.COMMIT_AUTHOR_EMAIL}"]
    await run("git", *identity, "commit", "-q", "-m", message, "--", *written)
    sha = await run("git", "rev-parse", "--short", "HEAD")
    return {"status": "committed", "mode": "git", "commit": sha, "branch": "", "files": written}


async def _gh(client: httpx.AsyncClient, method: str, url: str, **kw) -> dict:
    r = await client.request(method, url, headers=gitpr._headers(), **kw)  # noqa: SLF001
    if r.status_code >= 300:
        raise RuntimeError(f"GitHub {r.status_code}: {r.text[:200]}")
    return r.json()


async def _commit_github(files: dict[str, str], deleted: list[str], message: str,
                         branch: str, client: Optional[httpx.AsyncClient] = None) -> dict:
    """Коммит через GitHub Git Data API — когда в контейнере нет git."""
    repo = config.GITHUB_REPO
    base = config.GITHUB_BASE_BRANCH
    own = client is None
    client = client or httpx.AsyncClient(timeout=30)
    try:
        head = await _gh(client, "GET", f"{API}/repos/{repo}/git/ref/heads/{base}")
        base_sha = head["object"]["sha"]
        commit = await _gh(client, "GET", f"{API}/repos/{repo}/git/commits/{base_sha}")
        tree_items = []
        for rel, text in files.items():
            blob = await _gh(client, "POST", f"{API}/repos/{repo}/git/blobs",
                             json={"content": text, "encoding": "utf-8"})
            tree_items.append({"path": rel, "mode": "100644", "type": "blob", "sha": blob["sha"]})
        for rel in deleted:
            tree_items.append({"path": rel, "mode": "100644", "type": "blob", "sha": None})
        if not tree_items:
            return {"status": "empty", "message": "изменений нет"}
        tree = await _gh(client, "POST", f"{API}/repos/{repo}/git/trees",
                         json={"base_tree": commit["tree"]["sha"], "tree": tree_items})
        author = {"name": config.COMMIT_AUTHOR_NAME, "email": config.COMMIT_AUTHOR_EMAIL}
        new = await _gh(client, "POST", f"{API}/repos/{repo}/git/commits",
                        json={"message": message, "tree": tree["sha"], "parents": [base_sha],
                              "author": author, "committer": author})
        exists = await client.get(f"{API}/repos/{repo}/git/ref/heads/{branch}",
                                  headers=gitpr._headers())  # noqa: SLF001
        if exists.status_code == 404:
            await _gh(client, "POST", f"{API}/repos/{repo}/git/refs",
                      json={"ref": f"refs/heads/{branch}", "sha": new["sha"]})
        else:
            await _gh(client, "PATCH", f"{API}/repos/{repo}/git/refs/heads/{branch}",
                      json={"sha": new["sha"], "force": False})
        return {"status": "committed", "mode": "github", "commit": new["sha"][:7],
                "branch": branch, "files": sorted(files) + deleted}
    finally:
        if own:
            await client.aclose()


async def commit_project(pid: int, title: str = "", branch: str = "") -> dict:
    """Коммитит изменения копии платформы после проекта."""
    files, deleted = selfdev.changed_content()
    if not files and not deleted:
        return {"status": "empty", "message": "в копии платформы нет изменений"}
    message = _message(pid, title, sorted(files), deleted)
    repo = _git_repo()
    if repo:
        result = await _commit_git(repo, files, deleted, message)
    elif gitpr.configured():
        target = branch or config.GITHUB_COMMIT_BRANCH or f"ai/auto/{pid}"
        result = await _commit_github(files, deleted, message, target)
    else:
        return {"status": "disabled",
                "message": "некуда коммитить: нет git-репозитория и не задан GITHUB_TOKEN"}
    result.setdefault("message", message.splitlines()[0])
    log.info("коммит изменений проекта %s: %s", pid, result)
    return result
