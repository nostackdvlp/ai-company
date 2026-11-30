"""Каталог бесплатных OpenAI-совместимых API.

Здесь только официальные free tier'ы и публичные демо-эндпоинты: никаких
«слитых» ключей и обхода лимитов. Разведчик проверяет каждый адрес живым
запросом, поэтому устаревшие записи быстро отсеиваются сами.

Поля:
* title — название для панели;
* base_url — корень OpenAI-совместимого API (до /chat/completions);
* model — модель для пробного запроса, если список моделей недоступен;
* anonymous — пускает без ключа;
* signup_url, steps — что сделать владельцу, если нужен ключ;
* note — условия и лимиты.
"""
from __future__ import annotations

CATALOG: dict[str, dict] = {
    "cerebras": {
        "title": "Cerebras Cloud", "base_url": "https://api.cerebras.ai/v1",
        "model": "llama3.1-8b", "anonymous": False, "card_required": True,
        "signup_url": "https://cloud.cerebras.ai/",
        "steps": ["Войти через Google/GitHub", "Create API Key", "Прислать ключ в панель"],
        "note": "при регистрации требует привязку карты — пропускаем",
    },
    "sambanova": {
        "title": "SambaNova Cloud", "base_url": "https://api.sambanova.ai/v1",
        "model": "Meta-Llama-3.3-70B-Instruct", "anonymous": False,
        "signup_url": "https://cloud.sambanova.ai/",
        "steps": ["Зарегистрироваться по почте", "API Keys → Create", "Прислать ключ в панель"],
        "note": "проверено: без баланса отдаёт 402 PAYMENT_METHOD_REQUIRED — нужна оплата",
        "card_required": True,
    },
    "github": {
        "title": "GitHub Models", "base_url": "https://models.github.ai/inference",
        "model": "openai/gpt-4o-mini", "anonymous": False,
        "signup_url": "https://github.com/settings/tokens",
        "steps": ["Создать fine-grained токен с правом Models: read", "Прислать токен в панель"],
        "note": "бесплатно с лимитами GitHub; ключ — обычный PAT",
    },
    "huggingface": {
        "title": "Hugging Face Router", "base_url": "https://router.huggingface.co/v1",
        "model": "meta-llama/Llama-3.1-8B-Instruct", "anonymous": False,
        "signup_url": "https://huggingface.co/settings/tokens",
        "steps": ["Создать токен доступа (read)", "Прислать токен в панель"],
        "note": "небольшой бесплатный месячный лимит кредитов",
    },
    "chutes": {
        "title": "Chutes", "base_url": "https://llm.chutes.ai/v1",
        "model": "deepseek-ai/DeepSeek-V3", "anonymous": False,
        "signup_url": "https://chutes.ai/",
        "steps": ["Войти и создать API key", "Прислать ключ в панель"],
        "note": "free tier с щедрыми лимитами, периодически меняется",
    },
    "deepinfra": {
        "title": "DeepInfra", "base_url": "https://api.deepinfra.com/v1/openai",
        "model": "meta-llama/Meta-Llama-3.1-8B-Instruct", "anonymous": False,
        "signup_url": "https://deepinfra.com/dash/api_keys",
        "steps": ["Зарегистрироваться", "Создать API key", "Прислать ключ в панель"],
        "note": "есть бесплатный пробный кредит; дальше платно",
    },
    "novita": {
        "title": "Novita AI", "base_url": "https://api.novita.ai/v3/openai",
        "model": "meta-llama/llama-3.1-8b-instruct", "anonymous": False,
        "signup_url": "https://novita.ai/settings/key-management",
        "steps": ["Зарегистрироваться", "Создать ключ", "Прислать ключ в панель"],
        "note": "небольшой бесплатный кредит новым аккаунтам",
    },
    "hyperbolic": {
        "title": "Hyperbolic", "base_url": "https://api.hyperbolic.xyz/v1",
        "model": "meta-llama/Meta-Llama-3.1-8B-Instruct", "anonymous": False,
        "signup_url": "https://app.hyperbolic.xyz/settings",
        "steps": ["Зарегистрироваться", "Settings → API Keys", "Прислать ключ в панель"],
        "note": "бесплатный кредит при регистрации",
    },
    "llm7": {
        "title": "LLM7 (без ключа)", "base_url": "https://api.llm7.io/v1",
        "model": "gpt-4o-mini", "anonymous": True, "no_ticket": True,
        "note": "публичный шлюз; теперь требует ключ — тикет не создаём, нестабилен",
    },
    "kilo": {
        "title": "Kilo AI Gateway", "base_url": "https://ai-gateway.kilo.ai/api/v1",
        "model": "kilo-auto/free", "anonymous": True,
        "note": "работает без ключа, ~200 запросов в час с одного IP",
    },
    "ovh": {
        "title": "OVHcloud AI Endpoints", "base_url": "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1",
        "model": "gpt-oss-20b", "anonymous": True,
        "note": "без ключа: 2 запроса в минуту на модель с одного IP",
    },
    # Шлюз на сотни моделей: автопоиск взял бы первые из /models (платные).
    # Поэтому только вручную, с явными ID нулевых маршрутов (суффикс -free).
    "vercel": {
        "title": "Vercel AI Gateway", "base_url": "https://ai-gateway.vercel.sh/v1",
        "model": "nvidia/nemotron-3.5-lightning-free", "anonymous": False,
        "card_required": True, "no_ticket": True,
        "signup_url": "https://vercel.com/d?to=%2F%5Bteam%5D%2F%7E%2Fai-gateway%2Fapi-keys",
        "steps": ["Создать ключ AI Gateway в панели Vercel", "Включить провайдера вручную",
                  "Прислать ключ в панели «Нейросети»"],
        "note": "только вручную: $0-модели с суффиксом -free и $5/мес; "
                "free tier требует карту, лимиты не публикуются",
    },
}
