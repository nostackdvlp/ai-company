"""Project-specific model routing never falls back to global routes."""
import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import config, llm, db

async def main():
    config.LLM_MOCK = False
    router = llm.Router()
    other = llm.Lane("other", 0, "fake", "https://example.invalid", 0, 1)
    polza = llm.Lane("polza", 0, "fake", "https://example.invalid", 0, 1)
    router.lanes = {"other": other, "polza": polza}
    fallback = llm.Route(other, "default")
    router.routes = {tier: [fallback] for tier in ("fast", "strong", "code")}
    target = "polza:openai/gpt-6.1-terra"
    calls = []
    async def call(route, messages, **kwargs):
        calls.append(route.key)
        return '{"ok":true}'
    router._call = call
    for tier in ("fast", "strong", "code"):
        assert await router.chat(tier, [], model_lock=target) == '{"ok":true}'
    assert calls == [target] * 3
    assert router.routes["fast"] == [fallback]
    assert await llm.complete_json(router, "strong", "system", "user", model_lock=target) == {"ok": True}
    assert calls[-1] == target
    async def fail(route, messages, **kwargs):
        calls.append(route.key)
        raise RuntimeError("unavailable")
    router._call = fail
    try:
        await router.chat("fast", [], model_lock=target)
    except llm.LLMUnavailable:
        pass
    else:
        raise AssertionError("must fail closed")
    assert all(x == target for x in calls)
    router.lanes.pop("polza")
    try:
        await router.chat("fast", [], model_lock=target)
    except llm.LLMUnavailable:
        pass
    else:
        raise AssertionError("missing provider must not fall back")
    print("Strict model routing: PASS")

if __name__ == "__main__":
    asyncio.run(main())
