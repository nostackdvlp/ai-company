"""Веб-панель управления: проекты, задачи, результаты, файлы, провайдеры нейросетей, настройки.

По умолчанию слушает только 127.0.0.1 (доступ только с этого компьютера).
Если задан DASHBOARD_TOKEN, каждый запрос к API должен нести этот пароль.
"""
from __future__ import annotations

import base64
import io
import os
import re
import time
import zipfile
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict

from . import (actions, config, db, deploy, gitpr, providers, safety, scout, selfcommit,
               selfdev, storage, tools)
from .agents import ROLES
from .llm import LLMUnavailable
from .orchestrator import Orchestrator, _list_files, _project_dir

STATIC = Path(__file__).parent / "static"
ENV_FILE = Path(os.environ.get("ENV_FILE", ".env"))


class GoalIn(BaseModel):
    model_config = ConfigDict(protected_namespaces=())
    goal: str
    model_lock: Optional[str] = None


class ModelTestIn(BaseModel):
    model_config = ConfigDict(protected_namespaces=())
    model_lock: str


class MessageIn(BaseModel):
    text: str


class ChatIn(BaseModel):
    message: str
    history: list[dict] = []
    tier: str = "fast"

class UploadIn(BaseModel):
    filename: str
    content_base64: str


class RoutesIn(BaseModel):
    routes: dict[str, list[str]]


class ProviderIn(BaseModel):
    name: str
    title: str = ""
    base_url: str
    key_env: str = ""
    api_key: str = ""
    min_interval: float = 2.0
    max_concurrent: int = 1
    note: str = ""


class KeyIn(BaseModel):
    api_key: str


class SettingsIn(BaseModel):
    values: dict[str, object]


def create_app(orchestrator: Orchestrator) -> FastAPI:
    router = orchestrator.router
    app = FastAPI(title="AI Company", docs_url=None, redoc_url=None)

    @app.middleware("http")
    async def auth(request: Request, call_next):
        if request.url.path == "/health":
            return await call_next(request)
        if config.WEB_PUBLIC and not config.DASHBOARD_TOKEN:
            return JSONResponse({"detail": "панель заблокирована: задайте DASHBOARD_TOKEN"}, status_code=503)
        if config.DASHBOARD_TOKEN and request.url.path.startswith("/api/"):
            token = (request.headers.get("x-token") or request.query_params.get("token")
                     or request.cookies.get("token") or "")
            if token != config.DASHBOARD_TOKEN:
                return JSONResponse({"detail": "нужен пароль панели"}, status_code=401)
        return await call_next(request)

    @app.exception_handler(ValueError)
    async def value_error(_: Request, exc: ValueError):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.get("/health")
    async def health():
        return {"ok": True, "jobs": len(orchestrator.jobs),
                "commit": (os.getenv("RENDER_GIT_COMMIT") or "")[:7],
                "max_tokens": config.LLM_MAX_TOKENS}

    @app.get("/", response_class=HTMLResponse)
    async def index():
        # no-store: после деплоя панель не должна показывать старый интерфейс из кэша
        return HTMLResponse((STATIC / "index.html").read_text(encoding="utf-8"),
                            headers={"Cache-Control": "no-store"})

    # ---------- обзор ----------

    @app.get("/api/overview")
    async def overview():
        st = router.status()
        routes = st["routes"]
        usage = await db.llm_usage_since(time.time() - 86400)
        return {
            "counts": await db.project_counts(),
            "activity": orchestrator.activity(),
            "settings": db.current_settings(),
            "models": {
                "total": len(routes),
                "ok": sum(1 for r in routes if r["state"] != "cooldown"),
                "cooldown": sum(1 for r in routes if r["state"] == "cooldown"),
                "providers": sum(1 for p in st["providers"]
                                 if (p["keys"] or p["anonymous"]) and p["enabled"] and p["url_ok"]),
            },
            "usage_24h": {
                "calls": sum(int(u["calls"]) for u in usage),
                "ok": sum(int(u["ok_calls"] or 0) for u in usage),
                "tokens": sum(int(u["prompt_tokens"] or 0) + int(u["completion_tokens"] or 0) for u in usage),
            },
            "telegram": bool(config.TELEGRAM_BOT_TOKEN),
            "tools": {"web": config.WEB_TOOLS_ENABLED, "code": config.CODE_EXEC_ENABLED,
                      "sandbox": await tools.sandbox_status()},
            "roles": {k: {"name": r.name, "title": r.title} for k, r in ROLES.items()},
        }

    # ---------- проекты ----------

    @app.get("/api/projects")
    async def list_projects(limit: int = 50):
        return await db.list_projects(min(limit, 500))

    @app.post("/api/projects")
    async def create_project(body: GoalIn):
        model_lock = (body.model_lock or "").strip() or None
        if model_lock and not router.locked_routes(model_lock):
            raise ValueError("У выбранного провайдера нет доступного ключа")
        pid = await actions.create_project(body.goal, source="web", model_lock=model_lock)
        return {"id": pid}

    @app.post("/api/models/test")
    async def test_model(body: ModelTestIn):
        spec = body.model_lock.strip()
        if not router.locked_routes(spec):
            raise ValueError("У выбранного провайдера нет доступного ключа")
        try:
            reply = await router.chat("fast", [{"role":"user","content":"Ответь одним словом OK."}], model_lock=spec)
        except LLMUnavailable as e:
            raise HTTPException(503, str(e))
        return {"model": spec, "reply": reply[:200]}

    # ---------- развитие самой платформы ----------

    @app.get("/api/platform")
    async def platform_status():
        if not config.SELFDEV_ENABLED:
            return {"enabled": False, "reason": "доступ к коду платформы выключен (SELFDEV_ENABLED=0)"}
        try:
            selfdev.ensure_copy()
            changed = selfdev.changed_files()
            return {"enabled": True, "source": str(selfdev.source_root()),
                    "workdir": str(selfdev.work_dir()), "files": len(selfdev.list_files()),
                    "changed": changed, "tools": list(selfdev.TOOLS),
                    "deploy": deploy.status(), "github": gitpr.status(),
                    "commit": selfcommit.status()}
        except Exception as e:
            return {"enabled": False, "reason": f"{type(e).__name__}: {e}",
                    "deploy": deploy.status(), "github": gitpr.status(),
                    "commit": selfcommit.status()}

    @app.post("/api/projects/{pid}/commit")
    async def platform_commit(pid: int):
        """Коммит изменений платформы, сделанных в проекте (вручную или автоматически)."""
        p = await db.get_project(pid)
        if not p or not selfdev.is_platform(p["goal"]):
            raise ValueError("коммит доступен только для проекта по платформе")
        res = await selfcommit.commit_project(pid, p.get("title") or "")
        if res.get("status") == "committed":
            await db.log_event(pid, "system", "platform_commit",
                               f"{res.get('commit')} → {res.get('branch') or 'локально'}")
        return res

    @app.post("/api/chat")
    async def chat(body: ChatIn):
        """Чат с платформой для мелких задач без создания проекта."""
        text = (body.message or "").strip()
        if not text:
            raise ValueError("сообщение пустое")
        if len(text) > 8000:
            raise ValueError("слишком длинное сообщение (до 8000 символов)")
        tier = body.tier if body.tier in ("fast", "strong", "code") else "fast"
        messages = [{"role": "system", "content":
                     "Ты — полезный ассистент платформы AI-компания. "
                     "Отвечай на русском языке, по делу, без лишней воды. "
                     "Для мелких задач (объяснить, посчитать, подправить текст, "
                     "написать короткий фрагмент кода) отвечай сразу, без создания проекта. "
                     "Если задача большая — предложи пользователю создать проект."}]
        for m in (body.history or [])[-20:]:
            role = m.get("role")
            content = str(m.get("content") or "")[:8000]
            if role in ("user", "assistant") and content:
                messages.append({"role": role, "content": content})
        messages.append({"role": "user", "content": text})
        try:
            reply = await router.chat(tier, messages)
        except LLMUnavailable as e:
            raise HTTPException(503, str(e))
        return {"reply": reply}

    @app.post("/api/projects/platform")
    async def create_platform_project(body: GoalIn):
        if not config.SELFDEV_ENABLED:
            raise HTTPException(400, "доступ к коду платформы выключен (SELFDEV_ENABLED=0)")
        goal = body.goal.strip()
        if len(goal) < 10:
            raise ValueError("Опишите, что улучшить в платформе, подробнее")
        pid = await actions.create_project(selfdev.TAG + goal, source="web (платформа)")
        return {"id": pid}

    @app.get("/api/projects/{pid}")
    async def get_project(pid: int):
        p = await db.get_project(pid)
        if not p:
            raise HTTPException(404, "проект не найден")
        tasks = await db.project_tasks(pid)
        active = {(i.get("seq"), i.get("kind")) for i in orchestrator.activity() if i["project_id"] == pid}
        for t in tasks:
            t["role"] = ROLES[t["assignee"]].label if t["assignee"] in ROLES else t["assignee"]
            t["active"] = any(seq == t["seq"] for seq, _ in active)
        return {
            "project": p, "tasks": tasks,
            "events": await db.project_events(pid, 150),
            "messages": await db.project_messages(pid, 50),
            "files": _list_files(pid),
            "activity": [i for i in orchestrator.activity() if i["project_id"] == pid],
        }

    @app.post("/api/projects/{pid}/pull-request")
    async def create_pull_request(pid: int):
        p = await db.get_project(pid)
        if not p:
            raise HTTPException(404, "проект не найден")
        if not selfdev.is_platform(p["goal"]):
            raise ValueError("PR доступен только для проектов по платформе")
        res = await gitpr.open_pr(pid, p.get("title") or "", selfdev.changed_files())
        if res.get("status") in ("created", "exists"):
            await db.log_event(pid, "system", "pull_request", f"{res['status']}: {res.get('url')}")
        return res

    # ---------- разведка провайдеров ----------

    @app.get("/api/scout")
    async def scout_status():
        return {**scout.status(), "tickets": await db.open_tasks()}

    @app.post("/api/scout")
    async def scout_run():
        return scout.start(orchestrator.router)

    @app.post("/api/tickets/{tid}/done")
    async def ticket_done(tid: int):
        await db.close_owner_task(tid)
        return {"message": "Задача закрыта"}

    # ---------- автодеплой ----------

    @app.get("/api/deploy")
    async def deploy_status():
        return deploy.status()

    @app.post("/api/deploy")
    async def deploy_start():
        return deploy.start()

    @app.delete("/api/projects/{pid}")
    async def delete_project(pid: int):
        orchestrator.cancel_project_jobs(pid)
        return {"message": await actions.delete_project(pid, source="web")}

    # Внимание: эти маршруты объявлены до /{action}, иначе FastAPI примет их за действие.
    @app.post("/api/projects/{pid}/message")
    async def post_message(pid: int, body: MessageIn):
        p = await db.get_project(pid)
        if not p:
            raise HTTPException(404, "проект не найден")
        text = body.text.strip()
        if not text:
            raise ValueError("сообщение пустое")
        if len(text) > 8000:
            raise ValueError("слишком длинное сообщение (до 8000 символов)")
        await db.log_event(pid, "owner", "message", text)
        hits = safety.scan(text)
        if hits:
            await db.log_event(pid, "system", "injection_warning",
                               "в сообщении владельца: " + ", ".join(hits[:5]))
        note = " · есть признаки инъекции, текст передан как данные" if hits else ""
        return {"message": "Сообщение добавлено — команда учтёт его в следующих задачах" + note}

    @app.post("/api/projects/{pid}/upload")
    async def upload_file(pid: int, body: UploadIn):
        p = await db.get_project(pid)
        if not p:
            raise HTTPException(404, "проект не найден")
        name = re.sub(r"[^\w.\- ()]", "_", Path(body.filename or "").name)[:120].strip()
        if not name or name.startswith("."):
            raise ValueError("нужно имя файла")
        try:
            raw = base64.b64decode(body.content_base64 or "", validate=True)
        except (ValueError, TypeError):
            raise ValueError("файл повреждён при загрузке")
        if not raw:
            raise ValueError("файл пустой")
        if len(raw) > 3 * 1024 * 1024:
            raise ValueError("файл больше 3 МБ")
        rel = f"uploads/{name}"
        target = _project_dir(pid) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        try:
            await db.save_file(pid, rel, raw.decode("utf-8"))
            kind = "текст"
        except UnicodeDecodeError:
            await db.save_file(pid, rel, "base64:" + base64.b64encode(raw).decode("ascii"))
            kind = "файл"
        hits = safety.scan(raw.decode("utf-8", errors="ignore"))
        if hits:
            await db.log_event(pid, "system", "injection_warning",
                               f"в файле {rel}: " + ", ".join(hits[:5]))
        note = " · есть признаки инъекции, файл передан как данные" if hits else ""
        return {"message": f"Загружено ({kind}): {rel}{note}", "path": rel}

    @app.post("/api/projects/{pid}/{action}")
    async def project_action(pid: int, action: str):
        fn = {"approve": actions.approve, "reject": actions.reject,
              "stop": actions.stop, "resume": actions.resume}.get(action)
        if not fn:
            raise HTTPException(404, "неизвестное действие")
        return {"message": await fn(pid, source="web")}

    @app.get("/api/projects/{pid}/files/{path:path}")
    async def get_file(pid: int, path: str, download: bool = False):
        root = _project_dir(pid).resolve()
        target = (root / path).resolve()
        if root not in target.parents or not target.is_file():
            raise HTTPException(404, "файл не найден")
        if download:
            return FileResponse(target, filename=target.name)
        try:
            return {"path": path, "content": target.read_text(encoding="utf-8")[:500_000]}
        except UnicodeDecodeError:
            return {"path": path, "content": "(двоичный файл — скачайте его)"}

    @app.get("/api/projects/{pid}/archive")
    async def archive(pid: int):
        root = _project_dir(pid)
        if not root.exists():
            raise HTTPException(404, "у проекта нет файлов")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in root.rglob("*"):
                if f.is_file():
                    zf.write(f, f.relative_to(root))
        return Response(buf.getvalue(), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="project_{pid}.zip"'})

    # ---------- провайдеры и модели ----------

    @app.get("/api/providers")
    async def get_providers():
        st = router.status()
        usage = await db.llm_usage_since(time.time() - 86400)
        st["usage_24h"] = usage
        st["available_models"] = router.available_models
        return st

    @app.put("/api/providers/routes")
    async def save_routes(body: RoutesIn):
        reg = providers.load()
        for tier in providers.TIERS:
            if tier in body.routes:
                reg["routes"][tier] = [str(x).strip() for x in body.routes[tier] if str(x).strip()]
        providers.save(reg)
        await storage.persist_registry()
        router.reload()
        return {"message": "Порядок моделей сохранён"}

    @app.post("/api/providers")
    async def add_provider(body: ProviderIn):
        name = re.sub(r"[^a-z0-9_-]", "", body.name.lower())
        if not name:
            raise ValueError("имя провайдера: латиница, цифры, - и _")
        key_env = body.key_env.strip() or f"{name.upper().replace('-', '_')}_API_KEY"
        reg = providers.load()
        reg["providers"][name] = {
            "title": body.title or name, "base_url": body.base_url.strip().rstrip("/"),
            "key_env": key_env, "min_interval": body.min_interval,
            "max_concurrent": body.max_concurrent, "enabled": True, "note": body.note,
        }
        providers.save(reg)
        await storage.persist_registry()
        if body.api_key.strip():
            await _set_env_key(key_env, body.api_key.strip(), append=False)
        router.reload()
        await router.validate_models()
        return {"message": f"Провайдер {name} добавлен"}

    @app.post("/api/providers/{name}/keys")
    async def add_key(name: str, body: KeyIn):
        reg = providers.load()
        p = reg["providers"].get(name)
        if not p:
            raise HTTPException(404, "провайдер не найден")
        await _set_env_key(p["key_env"], body.api_key.strip(), append=True)
        router.reload()
        await router.validate_models()
        return {"message": f"Ключ добавлен, всего ключей: {len(providers.keys_for(p))}"}

    @app.post("/api/providers/{name}/toggle")
    async def toggle_provider(name: str):
        reg = providers.load()
        p = reg["providers"].get(name)
        if not p:
            raise HTTPException(404, "провайдер не найден")
        p["enabled"] = not p.get("enabled", True)
        providers.save(reg)
        await storage.persist_registry()
        router.reload()
        return {"message": f"{name}: {'включён' if p['enabled'] else 'выключен'}"}

    @app.delete("/api/providers/{name}")
    async def delete_provider(name: str):
        reg = providers.load()
        if name not in reg["providers"]:
            raise HTTPException(404, "провайдер не найден")
        del reg["providers"][name]
        for tier in providers.TIERS:
            reg["routes"][tier] = [r for r in reg["routes"][tier] if not r.startswith(name + ":")]
        providers.save(reg)
        await storage.persist_registry()
        router.reload()
        return {"message": f"Провайдер {name} удалён (ключ в .env оставлен)"}

    @app.post("/api/providers/refresh")
    async def refresh_models():
        router.reload()
        await router.validate_models()
        for r in router.all_routes.values():
            r.cooldown_until = 0
            r.strikes = 0
        return {"message": "Списки моделей обновлены, паузы сброшены"}

    # ---------- настройки ----------

    @app.get("/api/settings")
    async def get_settings():
        return db.current_settings()

    @app.put("/api/settings")
    async def put_settings(body: SettingsIn):
        for k, v in body.values.items():
            await db.save_setting(k, v)
        return {"message": "Настройки сохранены", "settings": db.current_settings()}

    return app


async def _set_env_key(name: str, value: str, append: bool) -> None:
    """Записывает ключ в базу, в .env (если он есть) и в окружение процесса.
    append=True — добавить через запятую к уже существующим."""
    if not re.fullmatch(r"[A-Z0-9_]+", name):
        raise ValueError("имя переменной ключа: заглавные латинские буквы, цифры и _")
    if not value or "\n" in value or "," in value:
        raise ValueError("ключ пустой или содержит недопустимые символы")
    current = [k for k in os.environ.get(name, "").split(",") if k.strip()]
    if append:
        if value in current:
            raise ValueError("такой ключ уже добавлен")
        current.append(value)
    else:
        current = [value]
    joined = ",".join(current)
    await storage.persist_secret(name, joined)
    os.environ[name] = joined
    if ENV_FILE.exists():
        lines = ENV_FILE.read_text(encoding="utf-8").splitlines()
        for i, line in enumerate(lines):
            if line.startswith(f"{name}="):
                lines[i] = f"{name}={joined}"
                break
        else:
            lines.append(f"{name}={joined}")
        try:
            ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            pass
