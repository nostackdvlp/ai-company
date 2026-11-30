"""Реестр провайдеров нейросетей и маршрутов моделей.

Хранится в файле providers.json (редактируется вручную или через веб-панель).
Любой OpenAI-совместимый API добавляется без программирования: base_url + имя переменной с ключом.
Ключи лежат в .env; в одной переменной можно указать несколько ключей через запятую —
каждый ключ становится отдельной «полосой» со своим лимитом.
"""
from __future__ import annotations

import copy
import json
import os
import re
from pathlib import Path
from typing import Optional

PROVIDERS_FILE = Path(os.environ.get("PROVIDERS_FILE", "providers.json"))

DEFAULT_REGISTRY: dict = {
    "providers": {
        "nvidia": {
            "title": "NVIDIA Build", "base_url": "https://integrate.api.nvidia.com/v1",
            "key_env": "NVIDIA_API_KEY", "min_interval": 1.6, "max_concurrent": 4, "enabled": True,
            "note": "~40 запросов/мин, без дневного лимита",
        },
        "groq": {
            "title": "Groq", "base_url": "https://api.groq.com/openai/v1",
            "key_env": "GROQ_API_KEY", "min_interval": 2.5, "max_concurrent": 2, "enabled": True,
            "note": "~30 запросов/мин, дневные лимиты по токенам",
        },
        "openrouter": {
            "title": "OpenRouter", "base_url": "https://openrouter.ai/api/v1",
            "key_env": "OPENROUTER_API_KEY", "min_interval": 3.5, "max_concurrent": 1, "enabled": True,
            "note": "бесплатные модели :free — 50 запросов/день",
        },
        "gemini": {
            "title": "Google Gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
            "key_env": "GEMINI_API_KEY", "min_interval": 4.5, "max_concurrent": 1, "enabled": True,
            "note": "Flash ~20/день, Flash-Lite ~500/день; из России — только через VPN",
        },
        "kilo": {
            "title": "Kilo AI Gateway", "base_url": "https://ai-gateway.kilo.ai/api/v1",
            "key_env": "KILO_API_KEY", "anonymous": True, "min_interval": 18, "max_concurrent": 2,
            "enabled": True, "note": "работает без ключа: ~200 запросов/час с одного IP",
        },
        "ovh": {
            "title": "OVHcloud AI Endpoints", "base_url": "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1",
            "key_env": "OVH_AI_API_KEY", "anonymous": True, "min_interval": 31, "max_concurrent": 1,
            "enabled": True, "note": "без ключа: 2 запроса/мин на модель с одного IP",
        },
        "cloudflare": {
            "title": "Cloudflare Workers AI",
            "base_url": "https://api.cloudflare.com/client/v4/accounts/{CLOUDFLARE_ACCOUNT_ID}/ai/v1",
            "key_env": "CLOUDFLARE_API_TOKEN", "min_interval": 2, "max_concurrent": 2, "enabled": True,
            "note": "10 000 «нейронов»/день бесплатно; нужны токен и CLOUDFLARE_ACCOUNT_ID",
        },
        "zai": {
            "title": "Z.ai (GLM)", "base_url": "https://api.z.ai/api/paas/v4",
            "key_env": "ZAI_API_KEY", "min_interval": 3, "max_concurrent": 1, "enabled": False,
            "note": "бесплатных моделей сейчас нет (ошибка 1113: нужен баланс)",
        },
        "pollinations": {
            "title": "Pollinations", "base_url": "https://gen.pollinations.ai/v1",
            "key_env": "POLLINATIONS_API_KEY", "min_interval": 15, "max_concurrent": 1, "enabled": True,
            "note": "бесплатный ключ на enter.pollinations.ai, нестабилен",
        },
        "cohere": {
            "title": "Cohere (trial)", "base_url": "https://api.cohere.ai/compatibility/v1",
            "key_env": "COHERE_API_KEY", "min_interval": 3, "max_concurrent": 1, "enabled": True,
            "note": "1000 запросов в месяц, только некоммерческое использование",
        },
        "mistral": {
            "title": "Mistral", "base_url": "https://api.mistral.ai/v1",
            "key_env": "MISTRAL_API_KEY", "min_interval": 1.2, "max_concurrent": 2, "enabled": True,
            "note": "API платное (pay-as-you-go)",
        },
    },
    # Порядок = приоритет. strong — CEO/CTO/QA, code — разработчик, fast — аналитик/маркетолог.
    "routes": {
        "strong": [
            "nvidia:nvidia/nemotron-3-ultra-550b-a55b", "nvidia:mistralai/mistral-large-4-1t-a52b",
            "kilo:nvidia/nemotron-3-ultra-550b-a55b:free", "groq:openai/gpt-oss-120b",
            "cloudflare:@cf/openai/gpt-oss-120b", "ovh:gpt-oss-120b", "groq:qwen/qwen3.8-27b",
            "pollinations:deepseek/deepseek-v4.1-flash", "gemini:gemini-flash-latest",
            "openrouter:nvidia/nemotron-3-ultra-550b-a55b:free", "cohere:command-a-03-2025",
        ],
        "code": [
            "nvidia:nvidia/nemotron-3-ultra-550b-a55b", "nvidia:mistralai/mistral-large-4-1t-a52b",
            "kilo:kilo-auto/free", "nvidia:z-ai/glm-5.3-flash", "pollinations:deepseek/deepseek-v4.1-flash",
            "groq:openai/gpt-oss-120b", "cloudflare:@cf/qwen/qwen2.5-coder-32b-instruct",
            "ovh:gpt-oss-120b", "kilo:nvidia/nemotron-3-ultra-550b-a55b:free",
            "gemini:gemini-flash-latest", "openrouter:nvidia/nemotron-3-ultra-550b-a55b:free",
        ],
        "fast": [
            "nvidia:nvidia/nemotron-3-ultra-550b-a55b", "kilo:nvidia/nemotron-3-ultra-550b-a55b:free",
            "nvidia:mistralai/mistral-large-4-1t-a52b", "nvidia:minimaxai/minimax-m3.1-flash",
            "groq:qwen/qwen3.8-27b", "groq:openai/gpt-oss-20b", "cloudflare:@cf/openai/gpt-oss-120b",
            "ovh:gpt-oss-20b", "pollinations:openai/gpt-oss-20b", "gemini:gemini-flash-lite-latest", "openrouter:google/gemma-4-31b-it:free",
        ],
    },
}

TIERS = ("strong", "code", "fast")


_registry: Optional[dict] = None  # рабочая копия в памяти; источник истины — база (если есть) и файл


def _normalize(data: dict) -> dict:
    data.setdefault("providers", {})
    data.setdefault("routes", {})
    for tier in TIERS:
        data["routes"].setdefault(tier, [])
    return data


def load() -> dict:
    """Текущий реестр. При первом обращении читает providers.json или берёт значения по умолчанию."""
    global _registry
    if _registry is None:
        if PROVIDERS_FILE.exists():
            _registry = _normalize(json.loads(PROVIDERS_FILE.read_text(encoding="utf-8")))
        else:
            _registry = copy.deepcopy(DEFAULT_REGISTRY)
            _write_file(_registry)
    return copy.deepcopy(_registry)


def set_registry(data: dict) -> None:
    """Подменяет реестр (например, загруженным из базы при старте)."""
    global _registry
    validate(data)
    _registry = _normalize(copy.deepcopy(data))
    _write_file(_registry)


def save(data: dict) -> None:
    """Сохраняет в память и в файл. Запись в базу делает вызывающий код (await db.kv_set)."""
    set_registry(data)


def dumps() -> str:
    return json.dumps(load(), ensure_ascii=False)


def _write_file(data: dict) -> None:
    try:
        PROVIDERS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = PROVIDERS_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(PROVIDERS_FILE)
    except OSError:
        pass  # на хостинге без записи на диск достаточно базы


def validate(data: dict) -> None:
    providers = data.get("providers")
    routes = data.get("routes")
    if not isinstance(providers, dict) or not isinstance(routes, dict):
        raise ValueError("ожидаются разделы providers и routes")
    for name, p in providers.items():
        if not isinstance(p, dict) or not str(p.get("base_url", "")).startswith("http"):
            raise ValueError(f"провайдер {name}: нужен base_url, начинающийся с http")
        if not p.get("key_env"):
            raise ValueError(f"провайдер {name}: нужен key_env (имя переменной с ключом в .env)")
    for tier, lst in routes.items():
        if not isinstance(lst, list):
            raise ValueError(f"маршрут {tier} должен быть списком")
        for item in lst:
            if ":" not in str(item):
                raise ValueError(f"маршрут {tier}: «{item}» — нужен формат провайдер:модель")


def keys_for(provider: dict) -> list[str]:
    """Ключи провайдера. Для анонимных провайдеров без ключа — одна «пустая» полоса."""
    raw = os.environ.get(provider.get("key_env", ""), "")
    keys = [k.strip() for k in raw.split(",") if k.strip()]
    if not keys and provider.get("anonymous"):
        keys = [""]
    return keys


def resolve_url(provider: dict) -> Optional[str]:
    """Подставляет переменные окружения в base_url ({CLOUDFLARE_ACCOUNT_ID}). None — если чего-то нет."""
    url = str(provider.get("base_url", "")).rstrip("/")
    missing = [v for v in re.findall(r"\{(\w+)\}", url) if not os.environ.get(v)]
    if missing:
        return None
    return re.sub(r"\{(\w+)\}", lambda m: os.environ[m.group(1)], url)
