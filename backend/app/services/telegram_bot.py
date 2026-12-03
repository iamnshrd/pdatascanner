from __future__ import annotations

import asyncio
import html
import logging
from typing import Any, Callable, Coroutine

import httpx

from app.config import settings
from app.db import Database
from app.models import EventGroupItem, LiveBookQuote, MarketItem

logger = logging.getLogger(__name__)


def _fmt_usd(val: float | None) -> str:
    if val is None:
        return "—"
    abs_v = abs(val)
    sign = "-" if val < 0 else ""
    if abs_v >= 1_000_000:
        return f"{sign}${abs_v / 1_000_000:.2f}M"
    if abs_v >= 1_000:
        return f"{sign}${abs_v / 1_000:.1f}k"
    return f"{sign}${abs_v:.0f}"


def _fmt_pct(val: float | None) -> str:
    if val is None:
        return "—"
    return f"{val * 100:.1f}%"


def _fmt_cents(val: float | None) -> str:
    if val is None:
        return "—"
    return f"{val * 100:.1f}¢"


class TelegramBotService:
    """Async Telegram Bot API client supporting Awakening push alerts, daily digests, and basic commands."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self.token = settings.telegram_bot_token.strip()
        self.chat_id = settings.telegram_chat_id.strip()
        self._poll_task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._offset = 0

    @property
    def enabled(self) -> bool:
        return bool(settings.telegram_enabled and self.token and self.chat_id)

    @property
    def api_base(self) -> str:
        return f"https://api.telegram.org/bot{self.token}"

    async def send_message(
        self,
        text: str,
        chat_id: str | None = None,
        reply_markup: dict[str, Any] | None = None,
    ) -> bool:
        if not self.enabled:
            return False
        target = chat_id or self.chat_id
        payload: dict[str, Any] = {
            "chat_id": target,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(f"{self.api_base}/sendMessage", json=payload)
                resp.raise_for_status()
            return True
        except Exception as exc:
            logger.warning("Telegram sendMessage failed: %s", exc)
            return False

    def format_awakening_alert(self, item: MarketItem, live: LiveBookQuote | None) -> tuple[str, dict[str, Any]]:
        title = html.escape(item.event_title)
        outcome = html.escape(item.outcome_label or item.question)
        cats = html.escape(", ".join(item.categories[:3]) or "—")
        reasons = html.escape(" · ".join(item.trigger_reasons))

        live_line = "<i>Живой стакан недоступен</i>"
        if live and not live.error:
            bid_s = _fmt_cents(live.best_bid)
            ask_s = _fmt_cents(live.best_ask)
            spr_s = _fmt_cents(live.spread)
            depth_parts = []
            if live.bid_size_usd is not None:
                depth_parts.append(f"bid {_fmt_usd(live.bid_size_usd)}")
            if live.ask_size_usd is not None:
                depth_parts.append(f"ask {_fmt_usd(live.ask_size_usd)}")
            depth_txt = " / ".join(depth_parts) if depth_parts else "—"
            live_line = f"<b>Live book:</b> {bid_s} / {ask_s} (спред {spr_s}, глубина: {depth_txt})"

        dp = (
            f"{'+' if (item.prob_24h_change or 0) > 0 else ''}{(item.prob_24h_change or 0) * 100:.1f} п.п."
            if item.prob_24h_change is not None
            else "—"
        )
        dv = f"+{_fmt_usd(item.volume_24h_change)}" if (item.volume_24h_change or 0) > 0 else _fmt_usd(item.volume_24h_change)
        irr = f"{item.annualized_irr_pct:.1f}%/г" if item.annualized_irr_pct is not None else "—"
        age = f"{item.snapshot_age_min:.0f} мин" if item.snapshot_age_min is not None else "—"

        text = (
            f"<b>AWAKENING · {html.escape(item.source.upper())}</b>\n"
            f"<b>{title}</b>\n"
            f"Исход: {outcome}\n"
            f"Категории: {cats}\n"
            f"Триггер: <code>{reasons}</code>\n\n"
            f"Вероятность (pdata): <b>{_fmt_pct(item.probability)}</b> ({dp})\n"
            f"Объём 24ч: <b>{_fmt_usd(item.volume_24hr)}</b> (Δ {dv})\n"
            f"{live_line}\n"
            f"IRR: {irr} · Возраст pdata: {age}\n"
            f"Mute: <code>/mute {html.escape(item.source)}:{html.escape(item.event_id)}</code>"
        )

        buttons: list[dict[str, str]] = []
        if item.venue_url:
            buttons.append({"text": f"Открыть на {item.source.title()}", "url": item.venue_url})
        if item.pdata_url:
            buttons.append({"text": "pdata.world", "url": item.pdata_url})
        markup = {"inline_keyboard": [buttons]} if buttons else {}
        return text, markup

    async def send_awakening_alert(self, item: MarketItem, live: LiveBookQuote | None) -> bool:
        text, markup = self.format_awakening_alert(item, live)
        return await self.send_message(text, reply_markup=markup or None)

    def format_daily_digest(
        self,
        clean_tape: list[EventGroupItem],
        awakening: list[MarketItem],
        fresh: list[MarketItem],
        venue_status: dict[str, dict[str, Any]],
    ) -> str:
        lines: list[str] = ["<b>pdatascanner · Дайджест рынков</b>", ""]

        lines.append("<b>1. Clean Tape (топ событий 24ч):</b>")
        if clean_tape:
            for idx, ev in enumerate(clean_tape[:5], 1):
                lead = ev.lead_market
                url = ev.pdata_url or ev.venue_url or ""
                title = html.escape(ev.title)
                link = f'<a href="{html.escape(url)}">{title}</a>' if url else title
                lines.append(
                    f"{idx}. [{ev.source[:4]}] {link} — <b>{_fmt_usd(ev.total_volume_24hr)}</b> · "
                    f"{_fmt_pct(lead.probability)}"
                )
        else:
            lines.append("— нет рынков под текущие фильтры")

        lines.append("")
        lines.append("<b>2. Awakening (ускорение объёма):</b>")
        if awakening:
            for idx, m in enumerate(awakening[:5], 1):
                title = html.escape(m.event_title)
                url = m.pdata_url or m.venue_url or ""
                link = f'<a href="{html.escape(url)}">{title}</a>' if url else title
                reasons = html.escape(", ".join(m.trigger_reasons[:2]))
                lines.append(f"{idx}. [{m.source[:4]}] {link} — {_fmt_usd(m.volume_24hr)} ({reasons})")
        else:
            lines.append("— пока без сильных всплесков")

        lines.append("")
        lines.append("<b>3. Fresh Listings (&lt;48ч):</b>")
        if fresh:
            for idx, m in enumerate(fresh[:5], 1):
                title = html.escape(m.event_title)
                url = m.pdata_url or m.venue_url or ""
                link = f'<a href="{html.escape(url)}">{title}</a>' if url else title
                age_s = f"{m.age_hours:.0f}ч" if m.age_hours is not None else "new"
                lines.append(
                    f"{idx}. [{m.source[:4]}] {link} — {_fmt_usd(m.volume_24hr)} · "
                    f"{_fmt_pct(m.probability)} · {age_s} ({m.quote_tier})"
                )
        else:
            lines.append("— нет новых листингов под порог")

        # Venue cycle footer
        cycles = []
        for src in ("polymarket", "kalshi"):
            v = venue_status.get(src)
            if v and v.get("cycle_period_s"):
                cycles.append(f"{src}: ~{round(float(v['cycle_period_s']) / 60)}м")
        if cycles:
            lines.append("")
            lines.append(f"<i>Циклы pdata: {' · '.join(cycles)}</i>")

        return "\n".join(lines)

    async def send_daily_digest(
        self,
        clean_tape: list[EventGroupItem],
        awakening: list[MarketItem],
        fresh: list[MarketItem],
        venue_status: dict[str, dict[str, Any]],
    ) -> bool:
        text = self.format_daily_digest(clean_tape, awakening, fresh, venue_status)
        return await self.send_message(text)

    def start_command_polling(
        self,
        get_status_text: Callable[[], Coroutine[Any, Any, str]],
        get_digest_text: Callable[[], Coroutine[Any, Any, str]],
        get_top_text: Callable[[], Coroutine[Any, Any, str]],
    ) -> None:
        if not self.enabled or self._poll_task is not None:
            return
        self._stop_event.clear()
        self._poll_task = asyncio.create_task(
            self._poll_loop(get_status_text, get_digest_text, get_top_text),
            name="telegram-command-poller",
        )

    async def stop_command_polling(self) -> None:
        self._stop_event.set()
        if self._poll_task is not None:
            self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass
            self._poll_task = None

    async def _poll_loop(
        self,
        get_status_text: Callable[[], Coroutine[Any, Any, str]],
        get_digest_text: Callable[[], Coroutine[Any, Any, str]],
        get_top_text: Callable[[], Coroutine[Any, Any, str]],
    ) -> None:
        logger.info("Telegram command long-polling started for chat_id=%s", self.chat_id)
        while not self._stop_event.is_set():
            try:
                async with httpx.AsyncClient(timeout=35.0) as client:
                    resp = await client.get(
                        f"{self.api_base}/getUpdates",
                        params={"offset": self._offset, "timeout": 25},
                    )
                    resp.raise_for_status()
                    data = resp.json()
                for upd in data.get("result") or []:
                    self._offset = int(upd["update_id"]) + 1
                    msg = upd.get("message") or {}
                    chat_id = str((msg.get("chat") or {}).get("id", ""))
                    # Security guard: respond only to the authorized TELEGRAM_CHAT_ID
                    if chat_id != self.chat_id:
                        continue
                    text = str(msg.get("text") or "").strip()
                    if not text.startswith("/"):
                        continue
                    await self._handle_command(text, chat_id, get_status_text, get_digest_text, get_top_text)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("Telegram getUpdates error: %s", exc)
                await asyncio.sleep(5.0)

    async def _handle_command(
        self,
        text: str,
        chat_id: str,
        get_status_text: Callable[[], Coroutine[Any, Any, str]],
        get_digest_text: Callable[[], Coroutine[Any, Any, str]],
        get_top_text: Callable[[], Coroutine[Any, Any, str]],
    ) -> None:
        parts = text.split(maxsplit=1)
        cmd = parts[0].split("@")[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd in ("/start", "/help"):
            await self.send_message(
                "<b>pdatascanner bot</b>\n"
                "/status — статус циклов Polymarket/Kalshi и архива\n"
                "/digest — прислать полный дайджест сейчас\n"
                "/top — топ-5 Clean Tape прямо сейчас\n"
                "/mute source:event_id — скрыть событие\n"
                "/unmute source:event_id — вернуть событие",
                chat_id=chat_id,
            )
        elif cmd == "/status":
            await self.send_message(await get_status_text(), chat_id=chat_id)
        elif cmd == "/digest":
            await self.send_message(await get_digest_text(), chat_id=chat_id)
        elif cmd == "/top":
            await self.send_message(await get_top_text(), chat_id=chat_id)
        elif cmd == "/mute" and ":" in arg:
            src, eid = arg.split(":", 1)
            self.db.mute_event(src.strip().lower(), eid.strip(), reason="telegram /mute")
            await self.send_message(f"Событие <code>{html.escape(arg)}</code> скрыто.", chat_id=chat_id)
        elif cmd == "/unmute" and ":" in arg:
            src, eid = arg.split(":", 1)
            removed = self.db.unmute_event(src.strip().lower(), eid.strip())
            msg = f"Событие <code>{html.escape(arg)}</code> возвращено." if removed else "Событие не найдено в списке скрытых."
            await self.send_message(msg, chat_id=chat_id)
        else:
            await self.send_message("Неизвестная команда. Используйте /help.", chat_id=chat_id)
