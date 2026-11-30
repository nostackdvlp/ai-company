"""Настройки из переменных окружения (.env)."""
from __future__ import annotations

import os
from pathlib import Path


def _load_dotenv() -> None:
    """Читает .env, не перетирая уже заданные переменные окружения.

    Благодаря этому `python -m app.main` работает и без `source .env`
    (в Docker и в run_local.sh переменные уже заданы снаружи — они главнее).
    """
    path = os.environ.get("ENV_FILE") or ".env"
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        name = name.strip().removeprefix("export ").strip()
        if not name or name in os.environ:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ[name] = value


_load_dotenv()


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _bool(name: str, default: bool) -> bool:
    v = _env(name, "1" if default else "0").lower()
    return v in ("1", "true", "yes", "on", "да")


def _int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


TELEGRAM_BOT_TOKEN = _env("TELEGRAM_BOT_TOKEN")
OWNER_TELEGRAM_ID = _int("OWNER_TELEGRAM_ID", 0)

def _normalize_db_url(url: str) -> tuple[str, bool]:
    """postgres://… (как дают Supabase/Neon/Render) → postgresql+asyncpg://…; sslmode → флаг SSL."""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://"):]
    if not url.startswith("postgresql+asyncpg://"):
        return url, False
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query))
    ssl = query.pop("sslmode", "") in ("require", "verify-ca", "verify-full") or \
        any(h in parts.netloc for h in ("supabase.", "neon.tech"))
    query.pop("channel_binding", None)
    query.pop("pgbouncer", None)
    return urlunsplit(parts._replace(query=urlencode(query))), ssl


DATABASE_URL, DB_SSL = _normalize_db_url(_env("DATABASE_URL", "sqlite+aiosqlite:///./company.db"))
WORKSPACE_DIR = _env("WORKSPACE_DIR", "./workspace")

# Провайдеры нейросетей и порядок моделей — в providers.json (см. app/providers.py),
# ключи — в .env (несколько ключей одного провайдера можно указать через запятую).

LLM_MOCK = _bool("LLM_MOCK", False)  # для тестов без ключей
LLM_TIMEOUT = _int("LLM_TIMEOUT", 300)  # большие ответы бесплатных моделей идут медленно
LLM_MAX_TOKENS = _int("LLM_MAX_TOKENS", 32000)  # с запасом: модели тратят часть на «размышления»
# Лимит вывода для повтора, когда провайдер отверг запрос как слишком большой (413):
# у бесплатных тарифов в лимит входят и сам prompt, и зарезервированный max_tokens.
LLM_SMALL_MAX_TOKENS = _int("LLM_SMALL_MAX_TOKENS", 2048)

# Таймауты одного ответа. Раньше один зависший стрим держал задачу до 15 минут и
# блокировал всю цепочку зависимых задач; теперь быстрее передаём запрос другому маршруту.
LLM_FIRST_TOKEN_SEC = float(_env("LLM_FIRST_TOKEN_SEC", "25"))  # ждём первый токен
LLM_IDLE_SEC = float(_env("LLM_IDLE_SEC", "35"))                # пауза между токенами
LLM_MAX_GEN_SEC = float(_env("LLM_MAX_GEN_SEC", "360"))         # потолок на весь ответ
# Если первый маршрут молчит дольше этого — дублируем запрос на следующем свободном.
LLM_HEDGE_SEC = float(_env("LLM_HEDGE_SEC", "20"))              # 0 — выключить дубли
# Общий бюджет на один шаг со всеми попытками и повторами на других маршрутах:
# иначе четыре маршрута по LLM_MAX_GEN_SEC держат задачу четверть часа.
LLM_CHAT_MAX_SEC = float(_env("LLM_CHAT_MAX_SEC", "420"))

# Защита от бесконечной работы
MAX_LLM_CALLS_PER_PROJECT = _int("MAX_LLM_CALLS_PER_PROJECT", 200)
MAX_TASKS_PER_PROJECT = _int("MAX_TASKS_PER_PROJECT", 20)
# Самая длинная цепочка «задача → задача → …» в плане CEO. Длиннее — перестраиваем план:
# последовательная цепочка не даёт команде работать параллельно.
PLAN_MAX_CHAIN = _int("PLAN_MAX_CHAIN", 4)
MAX_REVISIONS = _int("MAX_REVISIONS", 2)
MAX_TASK_ERRORS = _int("MAX_TASK_ERRORS", 3)

# Согласование: план каждого проекта утверждает владелец
REQUIRE_PLAN_APPROVAL = _bool("REQUIRE_PLAN_APPROVAL", True)

# Инструменты агентов
WEB_TOOLS_ENABLED = _bool("WEB_TOOLS_ENABLED", True)    # поиск и чтение страниц
CODE_EXEC_ENABLED = _bool("CODE_EXEC_ENABLED", True)    # запуск кода в Docker-песочнице
MAX_TOOL_STEPS = _int("MAX_TOOL_STEPS", 8)              # вызовов инструментов на одну задачу

# Доступ агентов к исходному коду платформы (проекты с пометкой «[платформа] …»).
# Агенты работают с копией кода и собирают патч — прод не меняется сам.
SELFDEV_ENABLED = _bool("SELFDEV_ENABLED", True)
SELFDEV_SOURCE = _env("SELFDEV_SOURCE")  # откуда копировать код; по умолчанию — папка приложения
SELFDEV_MAX_FILE_KB = _int("SELFDEV_MAX_FILE_KB", 200)
# Сколько символов можно записать одним вызовом code_write. Больший фрагмент модель не
# успевает сгенерировать: ответ обрывается, JSON не закрывается и вся часть задачи гибнет.
SELFDEV_PAGE_CHARS = _int("SELFDEV_PAGE_CHARS", 8000)

# Автодеплой на Render (необязательно). Секреты — только в переменных окружения.
RENDER_DEPLOY_HOOK = _env("RENDER_DEPLOY_HOOK")   # ссылка Deploy Hook
RENDER_API_KEY = _env("RENDER_API_KEY")           # ключ Render API (списки деплоев, откат)
RENDER_SERVICE_ID = _env("RENDER_SERVICE_ID")     # srv-… идентификатор сервиса
DEPLOY_HEALTH_URL = _env("DEPLOY_HEALTH_URL")     # публичный https://…/health
DEPLOY_TIMEOUT = _int("DEPLOY_TIMEOUT", 900)      # секунд на сборку и запуск

# Публикация изменений платформы в GitHub (ветка + PR). Токен — только в окружении.
GITHUB_TOKEN = _env("GITHUB_TOKEN")
GITHUB_REPO = _env("GITHUB_REPO")                  # owner/name
GITHUB_BASE_BRANCH = _env("GITHUB_BASE_BRANCH", "main") or "main"

# Само-коммит изменений платформы: после проекта по платформе команда сама фиксирует
# свои правки в git — локально (если рядом есть чекаут) или через GitHub API.
AUTO_COMMIT_PLATFORM = _bool("AUTO_COMMIT_PLATFORM", True)
GIT_REPO_DIR = _env("GIT_REPO_DIR")  # чекаут репозитория; по умолчанию — папка приложения
# Пусто — коммит в ветку ai/auto/<номер>; main — сразу в основную (на Render это деплой).
GITHUB_COMMIT_BRANCH = _env("GITHUB_COMMIT_BRANCH", "") or ""
COMMIT_AUTHOR_NAME = _env("COMMIT_AUTHOR_NAME", "AI-компания") or "AI-компания"
COMMIT_AUTHOR_EMAIL = _env("COMMIT_AUTHOR_EMAIL", "ai-company@localhost") or "ai-company@localhost"

# Фоновый разведчик бесплатных провайдеров
SCOUT_ENABLED = _bool("SCOUT_ENABLED", True)
SCOUT_INTERVAL = _int("SCOUT_INTERVAL", 6 * 3600)   # как часто проверять каталог
SCOUT_FIRST_DELAY = _int("SCOUT_FIRST_DELAY", 180)  # первый запуск после старта
SCOUT_MAX_CANDIDATES = _int("SCOUT_MAX_CANDIDATES", 12)
SCOUT_TIMEOUT = _int("SCOUT_TIMEOUT", 45)
# Разведчик 2.0: искать в вебе НОВЫХ провайдеров, а не только проверять каталог.
# Кандидатов находит модель, адрес проверяется живым запросом перед добавлением.
SCOUT_DISCOVERY_ENABLED = _bool("SCOUT_DISCOVERY_ENABLED", True)
SCOUT_DISCOVERY_MAX = _int("SCOUT_DISCOVERY_MAX", 6)          # проверок за один проход
SCOUT_DISCOVERY_COOLDOWN = _int("SCOUT_DISCOVERY_COOLDOWN", 3 * 86400)  # пауза для мёртвых, с

# Авто-вывод мёртвых маршрутов: после N подряд ошибок провайдера (402 — оплата,
# 404 — модель, 5xx — сервер) маршрут убирается из тиров, а фоновый сторож пробует
# его коротким запросом и возвращает в работу, когда провайдер снова отвечает.
ROUTE_QUARANTINE_ENABLED = _bool("ROUTE_QUARANTINE_ENABLED", True)
ROUTE_QUARANTINE_AFTER = _int("ROUTE_QUARANTINE_AFTER", 3)      # ошибок подряд до вывода
ROUTE_PROBE_SEC = _int("ROUTE_PROBE_SEC", 600)                 # первая пауза перед проверкой
ROUTE_PROBE_MAX_SEC = _int("ROUTE_PROBE_MAX_SEC", 6 * 3600)    # потолок паузы (дальше — раз в 6 ч)
ROUTE_QUARANTINE_CHECK = _int("ROUTE_QUARANTINE_CHECK", 60)    # как часто сторож проверяет очередь

# Сколько задач команда выполняет одновременно (распределяются по разным провайдерам)
MAX_PARALLEL_TASKS = _int("MAX_PARALLEL_TASKS", 4)

# Дробление крупной задачи на независимые части, которые выполняются параллельно разными
# моделями, и сборка из них одного результата.
DECOMPOSE_ENABLED = _bool("DECOMPOSE_ENABLED", True)
MAX_SUBTASKS = _int("MAX_SUBTASKS", 3)              # на сколько частей дробить одну задачу
SUBTASK_MIN_CHARS = _int("SUBTASK_MIN_CHARS", 600)  # мелкие задачи не дробим — накладные расходы

TICK_SECONDS = float(_env("TICK_SECONDS", "2"))
JOB_TIMEOUT = float(_env("JOB_TIMEOUT", "3600"))  # потолок на одну единицу работы: план, задача, отчёт

# Веб-панель управления
WEB_ENABLED = _bool("WEB_ENABLED", True)
WEB_HOST = _env("WEB_HOST", "127.0.0.1")   # только с этого компьютера
WEB_PORT = _int("WEB_PORT", 8080)
# Хостинги вроде Render сами выдают порт и ждут подключений извне. Пустой,
# нулевой или нечисловой PORT (его могут выставлять инструменты разработки)
# не должен делать панель публичной.
_port = _int("PORT", 0)
if _port > 0:
    WEB_PORT = _port
    WEB_HOST = "0.0.0.0"
WEB_PUBLIC = WEB_HOST not in ("127.0.0.1", "localhost")
DASHBOARD_TOKEN = _env("DASHBOARD_TOKEN")  # если задан — панель спросит пароль

# Настройки, которые можно менять из панели на лету (сохраняются в базе)
RUNTIME_SETTINGS = {
    "REQUIRE_PLAN_APPROVAL": bool,
    "MAX_PARALLEL_TASKS": int,
    "MAX_LLM_CALLS_PER_PROJECT": int,
    "MAX_TASKS_PER_PROJECT": int,
    "MAX_REVISIONS": int,
    "WEB_TOOLS_ENABLED": bool,
    "CODE_EXEC_ENABLED": bool,
    "MAX_TOOL_STEPS": int,
    "DECOMPOSE_ENABLED": bool,
    "MAX_SUBTASKS": int,
}
