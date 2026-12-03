from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any

from app.clients.live_book import LiveBookVerifier
from app.clients.pdata import PDataClient
from app.db import Database, utc_now_iso
from app.models import CORE_VENUES, FilterConfig
from app.services.archival import ArchivalPipeline
from app.services.detectors import build_awakening, build_clean_tape, build_fresh_listings
from app.services.telegram_bot import TelegramBotService

logger = logging.getLogger(__name__)


class CollectorService:
    """Coordinates periodic pdata.world polling, Awakening alert dispatch, and optional archival hooks."""

    def __init__(
        self,
        db: Database,
        pdata: PDataClient,
        live_book: LiveBookVerifier,
        telegram: TelegramBotService,
        archival: ArchivalPipeline,
    ) -> None:
        self.db = db
        self.pdata = pdata
        self.live_book = live_book
        self.telegram = telegram
        self.archival = archival
        self._poll_lock = asyncio.Lock()

    async def poll_once(self) -> dict[str, Any]:
        if self._poll_lock.locked():
            return {"status": "already_running"}

        async with self._poll_lock:
            started_at = utc_now_iso()
            cfg = self.db.get_filter_config()
            sources = [v for v in cfg.venues if v in CORE_VENUES] or list(CORE_VENUES)

            try:
                status_payload, events, markets, pairs = await asyncio.gather(
                    self.pdata.fetch_status(),
                    self.pdata.fetch_events(
                        sources=sources,
                        categories=cfg.categories,
                        hide_price_derivatives=cfg.hide_price_derivatives,
                        max_pages=5,
                    ),
                    self.pdata.fetch_markets(
                        sources=sources,
                        categories=cfg.categories,
                        hide_price_derivatives=cfg.hide_price_derivatives,
                        volume_pages=8,
                        fresh_pages=3,
                        fresh_max_age_hours=cfg.fresh_max_age_hours,
                    ),
                    self.pdata.fetch_compare_pairs(left="polymarket", right="kalshi", limit=100),
                )

                venues_raw = status_payload.get("venues") or {}
                venue_status = {src: venues_raw[src] for src in CORE_VENUES if src in venues_raw}
                api_version = status_payload.get("api_version")

                self.db.replace_current_state(
                    events=events,
                    markets=markets,
                    pairs=pairs,
                    venue_status=venue_status,
                    api_version=api_version,
                )

                # Archival hook: strict NO-OP while ARCHIVE_ENABLED=false
                events_map = self.db.load_current_events()
                current_markets = self.db.load_current_markets()
                self.archival.record_snapshots_if_enabled(current_markets, events_map, cfg)
                await self.archival.process_due_paper_tape_checks(cfg)

                # Evaluate Telegram Awakening push alerts (with live venue order-book check)
                alerts_sent = await self._dispatch_awakening_alerts(current_markets, events_map, cfg)

                self.db.record_poll_run(
                    started_at=started_at,
                    status="ok",
                    events_count=len(events),
                    markets_count=len(markets),
                    pairs_count=len(pairs),
                    alerts_sent=alerts_sent,
                )
                logger.info(
                    "Poll complete: %d events, %d markets, %d pairs, %d alerts",
                    len(events),
                    len(markets),
                    len(pairs),
                    alerts_sent,
                )
                return {
                    "status": "ok",
                    "events_count": len(events),
                    "markets_count": len(markets),
                    "pairs_count": len(pairs),
                    "alerts_sent": alerts_sent,
                }
            except Exception as exc:
                logger.exception("Poll cycle failed")
                self.db.record_poll_run(started_at=started_at, status="error", error=str(exc))
                return {"status": "error", "error": str(exc)}

    async def _dispatch_awakening_alerts(
        self,
        current_markets: list[dict[str, Any]],
        events_map: dict[tuple[str, str], dict[str, Any]],
        cfg: FilterConfig,
    ) -> int:
        if not cfg.tg_awakening_enabled:
            return 0
        if not self.telegram.enabled and not self.archival.is_enabled(cfg):
            return 0

        muted_keys = self.db.get_muted_keys()
        venue_status = self.db.load_venue_status()
        candidates = build_awakening(
            raw_markets=current_markets,
            events_map=events_map,
            cfg=cfg,
            muted_keys=muted_keys,
            venue_status=venue_status,
            now=datetime.now(timezone.utc),
        )

        sent = 0
        seen_events: set[tuple[str, str]] = set()
        for item in candidates:
            ev_key = (item.source, item.event_id)
            if ev_key in seen_events:
                continue
            if item.volume_24hr < cfg.tg_awakening_min_vol_24hr:
                continue
            strong_vol = (item.vol_accel_ratio or 0.0) >= cfg.tg_awakening_min_vol_accel_ratio
            strong_prob = abs(item.prob_24h_change or 0.0) >= cfg.tg_awakening_min_abs_prob_change
            if not (strong_vol or strong_prob):
                continue
            if self.db.is_on_cooldown("awakening", item.source, item.event_id, cfg.tg_cooldown_hours):
                continue

            # Mandatory live order-book check against Polymarket/Kalshi before alerting
            live_quote = await self.live_book.get_quote(item.source, item.market_id, force_refresh=True)
            if not live_quote.error and live_quote.spread is not None and live_quote.spread > cfg.max_spread + 0.02:
                # Live spread widened past tradable tolerance — skip false alert
                continue

            self.archival.record_signal_and_schedule_paper_tape("awakening", item, live_quote, cfg)

            if self.telegram.enabled:
                ok = await self.telegram.send_awakening_alert(item, live_quote)
                if ok:
                    self.db.mark_alert_sent(
                        "awakening",
                        item.source,
                        item.event_id,
                        {"market_id": item.market_id, "reasons": item.trigger_reasons},
                    )
                    seen_events.add(ev_key)
                    sent += 1
            if sent >= 3:
                # Hard per-cycle cap to avoid bursting Telegram
                break
        return sent

    async def send_digest_now(self) -> dict[str, Any]:
        cfg = self.db.get_filter_config()
        markets = self.db.load_current_markets()
        events_map = self.db.load_current_events()
        muted_keys = self.db.get_muted_keys()
        venue_status = self.db.load_venue_status()
        now = datetime.now(timezone.utc)

        clean = build_clean_tape(markets, events_map, cfg, muted_keys, venue_status, now=now)
        awakening = build_awakening(markets, events_map, cfg, muted_keys, venue_status, now=now)
        fresh = build_fresh_listings(markets, events_map, cfg, muted_keys, venue_status, now=now)

        if not self.telegram.enabled:
            return {
                "sent": False,
                "reason": "Telegram is not configured (set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env)",
                "preview": self.telegram.format_daily_digest(clean, awakening, fresh, venue_status),
            }

        ok = await self.telegram.send_daily_digest(clean, awakening, fresh, venue_status)
        return {"sent": ok}
