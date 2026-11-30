"""Инструменты агентов: поиск в интернете, чтение страниц, запуск кода в песочнице.

Безопасность:
* fetch_url не ходит на локальные и внутренние адреса (иначе агент мог бы обратиться,
  например, к веб-панели на localhost и «утвердить» сам себе проект).
* Всё, что пришло из интернета, передаётся агенту как данные, а не инструкции.
* Код запускается только в Docker-контейнере: без сети, с лимитами CPU/памяти/времени,
  видит только папку своего проекта. Без Docker запуск кода просто недоступен.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import re
import shutil
import socket
import time
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, quote, quote_plus, unquote, urlparse

import httpx

from . import config

log = logging.getLogger("tools")

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
MAX_PAGE_CHARS = 12000
MAX_RUN_OUTPUT = 8000

_client: Optional[httpx.AsyncClient] = None


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=httpx.Timeout(25, connect=10), follow_redirects=False,
                                    headers={"User-Agent": UA, "Accept-Language": "ru,en;q=0.8"})
    return _client


# ---------- поиск ----------

async def web_search(query: str, max_results: int = 8) -> str:
    query = (query or "").strip()[:300]
    if not query:
        return "Ошибка: пустой запрос."
    errors = []
    # Порядок = качество выдачи. Прямой DuckDuckGo с серверных IP отдаёт 202 (антибот),
    # поэтому он ходит через прокси Jina, а последним страхует независимый индекс Marginalia.
    for engine in (_searxng, _jina_ddg, _marginalia):
        try:
            results = await engine(query, max_results)
        except Exception as e:  # пробуем следующий поисковик
            errors.append(f"{engine.__name__}: {type(e).__name__}")
            continue
        if results:
            lines = [f"Результаты поиска по запросу «{query}»:"]
            for i, (title, url, snippet) in enumerate(results[:max_results], 1):
                lines.append(f"{i}. {title}\n   {url}\n   {snippet}")
            return "\n".join(lines)
    return "Поиск не дал результатов" + (f" ({'; '.join(errors)})" if errors else "") + \
        ". Попробуйте переформулировать запрос."


async def _searxng(query: str, n: int) -> list:
    base = os.environ.get("SEARXNG_URL", "").rstrip("/")
    if not base:
        return []
    r = await _http().get(f"{base}/search", params={"q": query, "format": "json"})
    r.raise_for_status()
    return [(x.get("title", ""), x.get("url", ""), (x.get("content") or "")[:300])
            for x in r.json().get("results", [])[:n]]


def _unwrap_ddg(href: str) -> str:
    if "duckduckgo.com/l/" in href:
        q = parse_qs(urlparse(href if href.startswith("http") else "https:" + href).query)
        if q.get("uddg"):
            return unquote(q["uddg"][0])
    return href


def _md_text(block: str, limit: int = 300) -> str:
    """Сниппет из markdown-блока: без картинок, ссылок и разметки."""
    txt = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", block)
    txt = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", txt)
    txt = txt.replace("**", " ").replace("__", " ")
    return re.sub(r"\s+", " ", txt).strip()[:limit]


async def _jina_ddg(query: str, n: int) -> list:
    """DuckDuckGo через Jina Reader.

    Прямой запрос к duckduckgo.com с этого адреса возвращает 202 (антибот-заглушка),
    а Jina забирает страницу со своей стороны и отдаёт markdown с готовыми результатами.
    """
    target = "https://html.duckduckgo.com/html/?q=" + quote_plus(query)
    r = await _http().get("https://r.jina.ai/" + target, headers={"Accept": "text/plain"})
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    out, seen = [], set()
    # каждый результат — заголовок второго уровня со ссылкой, дальше сниппет
    for m in re.finditer(r"^## \[(.+?)\]\((https?://[^)\s]+)\)(.*?)(?=^## |\Z)",
                         r.text, re.M | re.S):
        url = _unwrap_ddg(m.group(2)).strip()
        if not url.startswith("http") or "duckduckgo.com" in url or url in seen:
            continue
        seen.add(url)
        out.append((m.group(1).strip(), url, _md_text(m.group(3))))
        if len(out) >= n:
            break
    return out


async def _marginalia(query: str, n: int) -> list:
    """Публичный JSON API Marginalia Search: независимый индекс, без ключа и без капчи."""
    r = await _http().get(f"https://api.marginalia.nu/public/search/{quote(query, safe='')}",
                          params={"count": max(5, n)}, timeout=40)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    out = []
    for item in (r.json().get("results") or [])[:n]:
        url = str(item.get("url") or "")
        if not url.startswith("http"):
            continue
        out.append((str(item.get("title") or url)[:200], url,
                    str(item.get("description") or "")[:300]))
    return out


# ---------- чтение страниц ----------

def _is_public_host(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast \
                or ip.is_unspecified:
            return False
    return True


async def is_public_url(url: str) -> bool:
    """Публичный ли адрес: пригодится для адресов, которые предложила модель."""
    host = urlparse(str(url or "")).hostname or ""
    if not host:
        return False
    return await asyncio.to_thread(_is_public_host, host)


async def fetch_url(url: str) -> str:
    url = (url or "").strip()
    if not re.match(r"^https?://", url):
        return "Ошибка: нужен адрес, начинающийся с http:// или https://"
    text, err = "", ""
    try:
        text = await _fetch_direct(url)
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
    if len(text) < 300:  # страница на JavaScript, защита от ботов или блокировка — пробуем Jina Reader
        try:
            text = await _fetch_jina(url) or text
        except Exception as e:
            err = err or f"{type(e).__name__}: {e}"
    if not text:
        return f"Не удалось открыть страницу {url}: {err or 'пустой ответ'}"
    if len(text) > MAX_PAGE_CHARS:
        text = text[:MAX_PAGE_CHARS] + "\n…(страница обрезана)"
    return f"Содержимое страницы {url}:\n{text}"


async def _fetch_direct(url: str) -> str:
    for _ in range(5):  # редиректы проверяем вручную: каждый адрес должен быть публичным
        host = urlparse(url).hostname or ""
        if not await asyncio.to_thread(_is_public_host, host):
            raise PermissionError("адрес недоступен (внутренняя сеть)")
        r = await _http().get(url)
        if r.is_redirect:
            url = str(r.next_request.url) if r.next_request else ""
            continue
        r.raise_for_status()
        ctype = r.headers.get("content-type", "")
        body = r.text[:3_000_000]
        if "html" not in ctype:
            return body[:MAX_PAGE_CHARS] if ctype.startswith("text/") or "json" in ctype else ""
        import trafilatura
        return (await asyncio.to_thread(trafilatura.extract, body, include_links=False,
                                        include_tables=True, favor_recall=True)) or ""
    raise RuntimeError("слишком много перенаправлений")


async def _fetch_jina(url: str) -> str:
    host = urlparse(url).hostname or ""
    if not await asyncio.to_thread(_is_public_host, host):
        return ""
    r = await _http().get("https://r.jina.ai/" + url, headers={"Accept": "text/plain"})
    if r.status_code != 200:
        return ""
    text = r.text
    i = text.find("Markdown Content:")
    return text[i + len("Markdown Content:"):].strip() if i >= 0 else text.strip()


# ---------- песочница для кода ----------

SANDBOX_IMAGE = os.environ.get("SANDBOX_IMAGE", "python:3.12-slim")
_docker_state = {"ok": False, "checked": 0.0, "detail": "", "image": False}


async def _run(cmd: list[str], timeout: float) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.STDOUT)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return -9, "превышено время"
    return proc.returncode or 0, out.decode("utf-8", "replace")


def docker_path() -> Optional[str]:
    return shutil.which("docker") or next(
        (p for p in ("/usr/local/bin/docker", "/opt/homebrew/bin/docker",
                     "/Applications/Docker.app/Contents/Resources/bin/docker") if os.path.exists(p)), None)


async def sandbox_status(force: bool = False) -> dict:
    """Проверяет Docker не чаще раза в 2 минуты; при первом успехе скачивает образ песочницы."""
    now = time.time()
    if not force and now - _docker_state["checked"] < 120:
        return dict(_docker_state)
    _docker_state["checked"] = now
    docker = docker_path()
    if not docker:
        _docker_state.update(ok=False, detail="Docker не установлен")
        return dict(_docker_state)
    code, out = await _run([docker, "info", "--format", "{{.ServerVersion}}"], 20)
    if code != 0:
        _docker_state.update(ok=False, detail="Docker установлен, но не запущен")
        return dict(_docker_state)
    if not _docker_state["image"]:
        code, _ = await _run([docker, "image", "inspect", SANDBOX_IMAGE], 20)
        if code != 0:
            log.info("скачиваю образ песочницы %s…", SANDBOX_IMAGE)
            code, out = await _run([docker, "pull", SANDBOX_IMAGE], 600)
        _docker_state["image"] = code == 0
        if code != 0:
            _docker_state.update(ok=False, detail=f"не удалось скачать образ: {out[-200:]}")
            return dict(_docker_state)
    _docker_state.update(ok=True, detail=f"Docker {out.strip()}")
    return dict(_docker_state)


async def run_code(project_dir: Path, command: str = "", code: str = "", timeout: int = 60) -> str:
    st = await sandbox_status()
    if not st["ok"]:
        return f"Запуск кода недоступен: {st['detail']}. Продолжай без запуска."
    project_dir.mkdir(parents=True, exist_ok=True)
    if code:
        snippet = project_dir / ".sandbox" / "snippet.py"
        snippet.parent.mkdir(parents=True, exist_ok=True)
        snippet.write_text(code, encoding="utf-8")
        command = command or "python .sandbox/snippet.py"
    command = (command or "").strip()
    if not command:
        return "Ошибка: укажи command (например «python main.py») или code."
    timeout = max(5, min(int(timeout or 60), 180))
    cmd = [
        docker_path(), "run", "--rm", "--network", "none",
        "--memory", "512m", "--memory-swap", "512m", "--cpus", "1", "--pids-limit", "128",
        "--read-only", "--tmpfs", "/tmp:rw,size=128m", "--security-opt", "no-new-privileges",
        "--cap-drop", "ALL", "--user", "1000:1000", "-e", "HOME=/tmp", "-e", "PYTHONDONTWRITEBYTECODE=1",
        "-v", f"{project_dir.resolve()}:/work", "-w", "/work",
        SANDBOX_IMAGE, "timeout", str(timeout), "sh", "-c", command,
    ]
    started = time.time()
    rc, out = await _run(cmd, timeout + 30)
    out = out.strip()
    if len(out) > MAX_RUN_OUTPUT:
        out = out[:MAX_RUN_OUTPUT // 2] + "\n…(вывод обрезан)…\n" + out[-MAX_RUN_OUTPUT // 2:]
    status = "превышено время" if rc in (124, -9) else f"код выхода {rc}"
    return (f"Команда: {command}\n{status}, {time.time() - started:.1f} с\n"
            f"(в песочнице нет интернета: pip install не сработает, используй стандартную библиотеку)\n"
            f"Вывод:\n{out or '(пусто)'}")


async def close() -> None:
    if _client is not None:
        await _client.aclose()
