from __future__ import annotations

import asyncio
import base64
import logging
import secrets
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.clients.gdrive import GDriveUploader
from app.clients.live_book import LiveBookVerifier
from app.clients.pdata import PDataClient
from app.config import Settings, settings
from app.db import Database
from app.models import FilterConfig
from app.routers.api import router as api_router
from app.services.archival import ArchivalPipeline
from app.services.collector import CollectorService
from app.services.detectors import build_awakening, build_clean_tape, build_fresh_listings
from app.services.telegram_bot import TelegramBotService

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("pdatascanner")


@dataclass
class AppContext:
    settings: Settings
    db: Database
    pdata: PDataClient
    live_book: LiveBookVerifier
    gdrive: GDriveUploader
    telegram: TelegramBotService
    archival: ArchivalPipeline
    collector: CollectorService
    scheduler: AsyncIOScheduler

    def reschedule_digest_jobs(self, cfg: FilterConfig) -> None:
        for job in list(self.scheduler.get_jobs()):
            if job.id.startswith("tg_digest_"):
                job.remove()
        if not cfg.tg_digest_enabled:
            return
        try:
            tz = ZoneInfo(cfg.tg_timezone)
        except Exception:
            tz = timezone.utc
        for idx, hhmm in enumerate(cfg.tg_digest_times):
            parts = hhmm.strip().split(":")
            if len(parts) != 2:
                continue
            try:
                hour, minute = int(parts[0]), int(parts[1])
            except ValueError:
                continue
            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                continue
            self.scheduler.add_job(
                self.collector.send_digest_now,
                trigger=CronTrigger(hour=hour, minute=minute, timezone=tz),
                id=f"tg_digest_{idx}",
                replace_existing=True,
            )


def create_app(custom_settings: Settings | None = None, enable_scheduler: bool = True) -> FastAPI:
    cfg_env = custom_settings or settings
    db = Database(db_path=cfg_env.db_path)
    pdata = PDataClient(base_url=cfg_env.pdata_base_url, user_agent=cfg_env.pdata_user_agent)
    live_book = LiveBookVerifier(db=db)
    gdrive = GDriveUploader(token_file=cfg_env.gdrive_token_file, folder_id=cfg_env.gdrive_folder_id)
    telegram = TelegramBotService(db=db)
    archival = ArchivalPipeline(
        db=db,
        pdata=pdata,
        live_book=live_book,
        gdrive=gdrive,
        parquet_dir=cfg_env.parquet_dir,
    )
    collector = CollectorService(
        db=db,
        pdata=pdata,
        live_book=live_book,
        telegram=telegram,
        archival=archival,
    )
    scheduler = AsyncIOScheduler(timezone=timezone.utc)
    ctx = AppContext(
        settings=cfg_env,
        db=db,
        pdata=pdata,
        live_book=live_book,
        gdrive=gdrive,
        telegram=telegram,
        archival=archival,
        collector=collector,
        scheduler=scheduler,
    )

    async def _tg_status_text() -> str:
        latest = db.get_latest_poll_run()
        v_stat = db.load_venue_status()
        arch = archival.status_summary()
        lines = ["<b>pdatascanner · Status</b>"]
        if latest:
            lines.append(
                f"Последний полл: <code>{latest['status']}</code> ({latest.get('markets_count', 0)} рынков, "
                f"{latest.get('pairs_count', 0)} пар)"
            )
        for src in ("polymarket", "kalshi"):
            v = v_stat.get(src)
            if v:
                cyc = round(float(v["cycle_period_s"]) / 60) if v.get("cycle_period_s") else "?"
                lines.append(f"• {src}: цикл ~{cyc}м, coverage={v.get('coverage')}")
        lines.append(
            f"Сбор архива: <code>{'ON' if arch['archive_enabled'] else 'OFF (ready)'}</code> · "
            f"SQLite: {arch['db_size_mb']} MB"
        )
        return "\n".join(lines)

    async def _tg_digest_text() -> str:
        f_cfg = db.get_filter_config()
        mkts = db.load_current_markets()
        evs = db.load_current_events()
        muted = db.get_muted_keys()
        vs = db.load_venue_status()
        now = datetime.now(timezone.utc)
        return telegram.format_daily_digest(
            build_clean_tape(mkts, evs, f_cfg, muted, vs, now=now),
            build_awakening(mkts, evs, f_cfg, muted, vs, now=now),
            build_fresh_listings(mkts, evs, f_cfg, muted, vs, now=now),
            vs,
        )

    async def _tg_top_text() -> str:
        f_cfg = db.get_filter_config()
        mkts = db.load_current_markets()
        evs = db.load_current_events()
        muted = db.get_muted_keys()
        vs = db.load_venue_status()
        clean = build_clean_tape(mkts, evs, f_cfg, muted, vs, now=datetime.now(timezone.utc))
        lines = ["<b>Top-5 Clean Tape</b>"]
        for i, ev in enumerate(clean[:5], 1):
            lines.append(
                f"{i}. [{ev.source[:4]}] {ev.title} — ${ev.total_volume_24hr:,.0f} "
                f"({(ev.lead_market.probability or 0) * 100:.1f}%)"
            )
        return "\n".join(lines) if len(lines) > 1 else "Нет рынков под текущие фильтры."

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.ctx = ctx
        if enable_scheduler:
            scheduler.add_job(
                collector.poll_once,
                trigger=IntervalTrigger(minutes=max(1, cfg_env.poll_interval_minutes)),
                id="pdata_poll",
                replace_existing=True,
                max_instances=1,
            )
            # Nightly archive job is scheduled cleanly, but executes a strict NO-OP while ARCHIVE_ENABLED=false
            scheduler.add_job(
                archival.run_daily_archive_job,
                trigger=CronTrigger(
                    hour=cfg_env.archive_export_hour_utc,
                    minute=cfg_env.archive_export_minute_utc,
                    timezone=timezone.utc,
                ),
                id="daily_archive_export",
                replace_existing=True,
                max_instances=1,
            )
            ctx.reschedule_digest_jobs(db.get_filter_config())
            scheduler.start()

            if cfg_env.poll_on_startup:
                asyncio.create_task(collector.poll_once(), name="startup-poll")

            telegram.start_command_polling(_tg_status_text, _tg_digest_text, _tg_top_text)

        yield

        if enable_scheduler:
            await telegram.stop_command_polling()
            if scheduler.running:
                scheduler.shutdown(wait=False)

    app = FastAPI(title="pdatascanner", version="0.1.0", lifespan=lifespan)
    app.state.ctx = ctx

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Optional Basic Auth middleware (enabled only if DASHBOARD_PASSWORD is set in .env)
    @app.middleware("http")
    async def optional_basic_auth(request: Request, call_next: Any) -> Response:
        if not cfg_env.auth_enabled or request.url.path == "/api/health":
            return await call_next(request)
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Basic "):
            try:
                decoded = base64.b64decode(auth_header[6:]).decode("utf-8")
                user, pwd = decoded.split(":", 1)
                if secrets.compare_digest(user, cfg_env.dashboard_username) and secrets.compare_digest(
                    pwd, cfg_env.dashboard_password
                ):
                    return await call_next(request)
            except Exception:
                pass
        return JSONResponse(
            status_code=401,
            content={"detail": "Authentication required"},
            headers={"WWW-Authenticate": 'Basic realm="pdatascanner"'},
        )

    app.include_router(api_router)

    static_dir = cfg_env.resolved_static_dir
    if static_dir:
        assets_dir = static_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        async def serve_spa(full_path: str) -> Response:
            if full_path.startswith("api/"):
                return JSONResponse(status_code=404, content={"detail": "Not found"})
            candidate = static_dir / full_path
            if full_path and candidate.is_file():
                return FileResponse(str(candidate))
            return FileResponse(str(static_dir / "index.html"))

    return app


app = create_app()
