"""Telegram-бот владельца: постановка задач, согласования, статусы, отчёты.

Работает в режиме long polling — серверу не нужен ни домен, ни открытые порты.
Отвечает только владельцу (OWNER_TELEGRAM_ID).
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message, TelegramObject,
)

from . import actions, config, db
from .agents import ROLES

log = logging.getLogger("bot")
router = Router()

STATUS_RU = {
    "planning": "🧠 CEO составляет план", "awaiting_approval": "⏳ ждёт вашего решения",
    "running": "⚙️ в работе", "done": "✅ завершён", "failed": "❌ остановлен",
    "cancelled": "🚫 отменён", "rejected": "↩️ план отклонён",
    "pending": "в очереди", "review": "на проверке QA",
}

HELP = """Я — интерфейс вашей AI-компании. Команда: Алекс (CEO), Марк (CTO), Ева (аналитик),
Ник (разработчик), Макс (QA), Лиза (маркетолог).

Просто напишите цель обычным сообщением — CEO составит план и пришлёт его на утверждение.

Команды:
/projects — последние проекты
/status N — задачи проекта N
/report N — итоговый отчёт проекта N
/stop N — остановить проект N
/limits — расход бесплатных лимитов за сутки
/help — эта справка

Подробное управление — в веб-панели на компьютере, где запущена система."""


class OwnerOnly(BaseMiddleware):
    async def __call__(self, handler: Callable[[TelegramObject, dict], Awaitable[Any]],
                       event: TelegramObject, data: dict) -> Any:
        user = getattr(event, "from_user", None)
        if user is None:
            return None
        if config.OWNER_TELEGRAM_ID and user.id == config.OWNER_TELEGRAM_ID:
            return await handler(event, data)
        if isinstance(event, Message) and not config.OWNER_TELEGRAM_ID:
            await event.answer(f"Ваш Telegram ID: {user.id}\n"
                               f"Впишите его в OWNER_TELEGRAM_ID в файле .env и перезапустите систему.")
        return None


router.message.outer_middleware(OwnerOnly())
router.callback_query.outer_middleware(OwnerOnly())


def _num(command: CommandObject) -> int | None:
    try:
        return int((command.args or "").strip().lstrip("#"))
    except ValueError:
        return None


@router.message(CommandStart())
@router.message(Command("help"))
async def cmd_help(m: Message) -> None:
    await m.answer(HELP)


@router.message(Command("projects"))
async def cmd_projects(m: Message) -> None:
    rows = await db.list_projects(10)
    if not rows:
        await m.answer("Проектов пока нет. Напишите цель, и команда начнёт работу.")
        return
    lines = [f"#{p['id']} {p['title'] or p['goal'][:60]} — {STATUS_RU.get(p['status'], p['status'])}"
             for p in rows]
    await m.answer("\n".join(lines))


@router.message(Command("status"))
async def cmd_status(m: Message, command: CommandObject) -> None:
    pid = _num(command)
    p = await db.get_project(pid) if pid else None
    if not p:
        await m.answer("Укажите номер проекта: /status 1")
        return
    lines = [f"#{pid} {p['title'] or p['goal'][:80]}",
             f"Статус: {STATUS_RU.get(p['status'], p['status'])}",
             f"Обращений к нейросетям: {p['llm_calls']} из {config.MAX_LLM_CALLS_PER_PROJECT}"]
    if p["paused_until"] > time.time():
        lines.append(f"Пауза из-за лимитов ещё ~{int((p['paused_until'] - time.time()) / 60) + 1} мин.")
    for t in await db.project_tasks(pid):
        extra = f", доработок: {t['revisions']}" if t["revisions"] else ""
        lines.append(f"{t['seq']}. {t['title']} — {ROLES[t['assignee']].name}: "
                     f"{STATUS_RU.get(t['status'], t['status'])}{extra}")
    await m.answer("\n".join(lines))


@router.message(Command("report"))
async def cmd_report(m: Message, command: CommandObject) -> None:
    pid = _num(command)
    p = await db.get_project(pid) if pid else None
    if not p:
        await m.answer("Укажите номер проекта: /report 1")
        return
    if not p["final_report"]:
        await m.answer("Итогового отчёта ещё нет. Текущее состояние: /status " + str(pid))
        return
    await send_long(m.bot, p["final_report"])
    path = os.path.join(config.WORKSPACE_DIR, f"project_{pid}", "REPORT.md")
    if os.path.exists(path):
        await m.answer_document(FSInputFile(path, filename=f"project_{pid}_report.md"))


@router.message(Command("stop"))
async def cmd_stop(m: Message, command: CommandObject) -> None:
    pid = _num(command)
    if not pid:
        await m.answer("Укажите номер проекта: /stop 1")
        return
    try:
        await m.answer(await actions.stop(pid))
    except ValueError as e:
        await m.answer(str(e))


@router.message(Command("limits"))
async def cmd_limits(m: Message) -> None:
    rows = await db.llm_usage_since(time.time() - 86400)
    if not rows:
        await m.answer("За последние сутки обращений к нейросетям не было.")
        return
    lines = ["Расход за 24 часа:"]
    for r in rows:
        tokens = int(r["prompt_tokens"] or 0) + int(r["completion_tokens"] or 0)
        failed = int(r["calls"]) - int(r["ok_calls"] or 0)
        lines.append(f"• {r['provider']} / {r['model']}: {r['ok_calls'] or 0} запросов, "
                     f"{tokens:,} токенов".replace(",", " ") + (f", ошибок: {failed}" if failed else ""))
    await m.answer("\n".join(lines))


@router.callback_query(F.data.startswith("approve:") | F.data.startswith("reject:"))
async def on_decision(c: CallbackQuery) -> None:
    action, _, raw = (c.data or "").partition(":")
    pid = int(raw) if raw.isdigit() else 0
    try:
        note = await (actions.approve(pid) if action == "approve" else actions.reject(pid))
    except ValueError as e:
        await c.answer(str(e))
        return
    await c.answer()
    if c.message:
        await c.message.edit_reply_markup(reply_markup=None)
        await c.message.answer(note)


@router.message(F.text & ~F.text.startswith("/"))
async def on_goal(m: Message) -> None:
    try:
        pid = await actions.create_project(m.text or "")
    except ValueError as e:
        await m.answer(str(e))
        return
    await m.answer(f"Принято. Проект #{pid} создан — CEO составляет план, пришлю его на утверждение.")


# ---------- отправка уведомлений из оркестратора ----------

async def send_long(bot: Bot, text: str, reply_markup=None) -> None:
    chunks = [text[i:i + 4000] for i in range(0, len(text), 4000)] or [""]
    for i, chunk in enumerate(chunks):
        markup = reply_markup if i == len(chunks) - 1 else None
        await bot.send_message(config.OWNER_TELEGRAM_ID, chunk, reply_markup=markup)


async def outbox_loop(bot: Bot) -> None:
    while True:
        try:
            for n in await db.pending_notifications():
                try:
                    if n["kind"] == "approval":
                        kb = InlineKeyboardMarkup(inline_keyboard=[[
                            InlineKeyboardButton(text="✅ Утвердить", callback_data=f"approve:{n['project_id']}"),
                            InlineKeyboardButton(text="↩️ Отклонить", callback_data=f"reject:{n['project_id']}"),
                        ]])
                        await send_long(bot, n["text"], reply_markup=kb)
                    elif n["kind"] == "file" and n["file_path"] and os.path.exists(n["file_path"]):
                        await bot.send_document(config.OWNER_TELEGRAM_ID, FSInputFile(n["file_path"]),
                                                caption=n["text"][:1000])
                    else:
                        await send_long(bot, n["text"])
                except Exception:
                    log.exception("не удалось отправить уведомление %s", n["id"])
                await db.mark_sent(n["id"])
        except Exception:
            log.exception("ошибка в цикле уведомлений")
        await asyncio.sleep(2)


async def run_bot() -> None:
    bot = Bot(config.TELEGRAM_BOT_TOKEN)
    dp = Dispatcher()
    dp.include_router(router)
    if config.OWNER_TELEGRAM_ID:
        sender = asyncio.create_task(outbox_loop(bot))
    else:
        log.warning("OWNER_TELEGRAM_ID не задан: напишите боту /start, чтобы узнать свой ID")
        sender = None
    try:
        await dp.start_polling(bot)
    finally:
        if sender:
            sender.cancel()
        await bot.session.close()
