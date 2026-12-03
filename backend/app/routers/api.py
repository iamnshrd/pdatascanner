from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.models import (
    ALL_CATEGORIES,
    CORE_VENUES,
    DEFAULT_INCLUDED_CATEGORIES,
    FilterConfig,
    LiveBookRequest,
    MuteEventRequest,
    get_preset_config,
)
from app.services.detectors import (
    build_awakening,
    build_clean_tape,
    build_discrepancy_pairs,
    build_fresh_listings,
    detect_date_monotonicity_violations,
)

router = APIRouter(prefix="/api", tags=["radar"])


def get_ctx(request: Request) -> Any:
    return request.app.state.ctx


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "ts": datetime.now(timezone.utc).isoformat()}


@router.get("/status")
async def get_status(ctx: Any = Depends(get_ctx)) -> dict[str, Any]:
    cfg = ctx.db.get_filter_config()
    venue_status = ctx.db.load_venue_status()
    latest_poll = ctx.db.get_latest_poll_run()
    markets = ctx.db.load_current_markets()
    events = ctx.db.load_current_events()
    pairs = ctx.db.load_compare_pairs()
    muted = ctx.db.list_muted_events()
    return {
        "now_utc": datetime.now(timezone.utc).isoformat(),
        "poll_interval_minutes": ctx.settings.poll_interval_minutes,
        "latest_poll": latest_poll,
        "venues": venue_status,
        "counts": {
            "events_loaded": len(events),
            "markets_loaded": len(markets),
            "pairs_loaded": len(pairs),
            "muted_events": len(muted),
        },
        "telegram": {
            "configured": ctx.telegram.enabled,
            "awakening_enabled": cfg.tg_awakening_enabled,
            "digest_enabled": cfg.tg_digest_enabled,
            "digest_times": cfg.tg_digest_times,
            "timezone": cfg.tg_timezone,
        },
        "archive": ctx.archival.status_summary(cfg),
        "all_categories": ALL_CATEGORIES,
        "default_categories": DEFAULT_INCLUDED_CATEGORIES,
        "core_venues": CORE_VENUES,
    }


@router.get("/radar/clean-tape")
async def get_clean_tape(
    search: str = Query(default=""),
    venue: str = Query(default="all"),
    sort_by: Literal["volume_24hr", "volume_change", "prob_change", "irr"] = Query(default="volume_24hr"),
    limit: int = Query(default=100, ge=1, le=500),
    ctx: Any = Depends(get_ctx),
) -> dict[str, Any]:
    cfg = ctx.db.get_filter_config()
    markets = ctx.db.load_current_markets()
    events_map = ctx.db.load_current_events()
    muted_keys = ctx.db.get_muted_keys()
    venue_status = ctx.db.load_venue_status()

    items = build_clean_tape(
        raw_markets=markets,
        events_map=events_map,
        cfg=cfg,
        muted_keys=muted_keys,
        venue_status=venue_status,
        search=search,
        venue_filter=venue,
        sort_by=sort_by,
    )
    return {
        "total": len(items),
        "items": [i.model_dump() for i in items[:limit]],
        "preset": cfg.preset_name,
    }


@router.get("/radar/awakening")
async def get_awakening(
    search: str = Query(default=""),
    venue: str = Query(default="all"),
    limit: int = Query(default=100, ge=1, le=500),
    ctx: Any = Depends(get_ctx),
) -> dict[str, Any]:
    cfg = ctx.db.get_filter_config()
    markets = ctx.db.load_current_markets()
    events_map = ctx.db.load_current_events()
    muted_keys = ctx.db.get_muted_keys()
    venue_status = ctx.db.load_venue_status()

    items = build_awakening(
        raw_markets=markets,
        events_map=events_map,
        cfg=cfg,
        muted_keys=muted_keys,
        venue_status=venue_status,
        search=search,
        venue_filter=venue,
    )
    return {
        "total": len(items),
        "items": [i.model_dump() for i in items[:limit]],
        "preset": cfg.preset_name,
    }


@router.get("/radar/fresh-listings")
async def get_fresh_listings(
    search: str = Query(default=""),
    venue: str = Query(default="all"),
    limit: int = Query(default=100, ge=1, le=500),
    ctx: Any = Depends(get_ctx),
) -> dict[str, Any]:
    cfg = ctx.db.get_filter_config()
    markets = ctx.db.load_current_markets()
    events_map = ctx.db.load_current_events()
    muted_keys = ctx.db.get_muted_keys()
    venue_status = ctx.db.load_venue_status()

    items = build_fresh_listings(
        raw_markets=markets,
        events_map=events_map,
        cfg=cfg,
        muted_keys=muted_keys,
        venue_status=venue_status,
        search=search,
        venue_filter=venue,
    )
    return {
        "total": len(items),
        "items": [i.model_dump() for i in items[:limit]],
        "preset": cfg.preset_name,
    }


@router.get("/radar/discrepancy")
async def get_discrepancy(
    search: str = Query(default=""),
    verify_live: bool = Query(default=False),
    verify_limit: int = Query(default=12, ge=1, le=30),
    ctx: Any = Depends(get_ctx),
) -> dict[str, Any]:
    cfg = ctx.db.get_filter_config()
    pairs = ctx.db.load_compare_pairs()
    markets = ctx.db.load_current_markets()
    events_map = ctx.db.load_current_events()
    muted_keys = ctx.db.get_muted_keys()
    venue_status = ctx.db.load_venue_status()

    preliminary = build_discrepancy_pairs(
        raw_pairs=pairs,
        raw_markets=markets,
        events_map=events_map,
        cfg=cfg,
        muted_keys=muted_keys,
        search=search,
    )

    live_quotes = {}
    if verify_live and preliminary:
        keys_to_check: list[tuple[str, str]] = []
        for p in preliminary[:verify_limit]:
            keys_to_check.append((p.left.source, p.left.market_id))
            keys_to_check.append((p.right.source, p.right.market_id))
        live_quotes = await ctx.live_book.get_quotes_batch(keys_to_check, force_refresh=True)
        final_pairs = build_discrepancy_pairs(
            raw_pairs=pairs,
            raw_markets=markets,
            events_map=events_map,
            cfg=cfg,
            muted_keys=muted_keys,
            live_quotes=live_quotes,
            search=search,
        )
    else:
        final_pairs = preliminary

    monotonicity = detect_date_monotonicity_violations(
        raw_markets=markets,
        events_map=events_map,
        cfg=cfg,
        muted_keys=muted_keys,
        venue_status=venue_status,
    )

    return {
        "pairs_total": len(final_pairs),
        "pairs": [p.model_dump() for p in final_pairs],
        "monotonicity_total": len(monotonicity),
        "monotonicity": [m.model_dump() for m in monotonicity],
        "live_verified": verify_live,
    }


@router.get("/events/{source}/{event_id}/similar")
async def get_similar_events(
    source: str,
    event_id: str,
    limit: int = Query(default=8, ge=1, le=20),
    ctx: Any = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        similar = await ctx.pdata.fetch_similar_events(source=source, event_id=event_id, limit=limit)
        return {"source": source, "event_id": event_id, "similar": similar}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"pdata /similar error: {exc}") from exc


@router.post("/live-book")
async def check_live_book(body: LiveBookRequest, ctx: Any = Depends(get_ctx)) -> dict[str, Any]:
    quote = await ctx.live_book.get_quote(body.source, body.market_id, force_refresh=body.force_refresh)
    return quote.model_dump()


@router.get("/settings")
async def get_settings(ctx: Any = Depends(get_ctx)) -> dict[str, Any]:
    return ctx.db.get_filter_config().model_dump()


@router.put("/settings")
async def update_settings(cfg: FilterConfig, ctx: Any = Depends(get_ctx)) -> dict[str, Any]:
    # Enforce core venues only unless explicitly extended in future
    cfg.venues = [v for v in cfg.venues if v in CORE_VENUES] or list(CORE_VENUES)
    saved = ctx.db.save_filter_config(cfg)
    ctx.reschedule_digest_jobs(saved)
    return saved.model_dump()


@router.post("/settings/preset/{name}")
async def apply_preset(name: Literal["strict", "balanced", "wide"], ctx: Any = Depends(get_ctx)) -> dict[str, Any]:
    current = ctx.db.get_filter_config()
    preset = get_preset_config(name)
    # Preserve user's chosen categories, Telegram schedule, and archive toggle across presets
    preset.categories = current.categories
    preset.tg_awakening_enabled = current.tg_awakening_enabled
    preset.tg_digest_enabled = current.tg_digest_enabled
    preset.tg_digest_times = current.tg_digest_times
    preset.tg_timezone = current.tg_timezone
    preset.tg_cooldown_hours = current.tg_cooldown_hours
    preset.archive_enabled = current.archive_enabled
    preset.gdrive_upload_enabled = current.gdrive_upload_enabled
    saved = ctx.db.save_filter_config(preset)
    return saved.model_dump()


@router.get("/muted")
async def list_muted(ctx: Any = Depends(get_ctx)) -> dict[str, Any]:
    items = ctx.db.list_muted_events()
    return {"total": len(items), "items": items}


@router.post("/muted")
async def mute_event(body: MuteEventRequest, ctx: Any = Depends(get_ctx)) -> dict[str, Any]:
    ctx.db.mute_event(body.source.lower(), body.event_id, title=body.title, reason=body.reason)
    return {"muted": True, "source": body.source.lower(), "event_id": body.event_id}


@router.delete("/muted/{source}/{event_id}")
async def unmute_event(source: str, event_id: str, ctx: Any = Depends(get_ctx)) -> dict[str, Any]:
    removed = ctx.db.unmute_event(source.lower(), event_id)
    return {"unmuted": removed, "source": source.lower(), "event_id": event_id}


@router.post("/actions/poll-now")
async def trigger_poll_now(ctx: Any = Depends(get_ctx)) -> dict[str, Any]:
    return await ctx.collector.poll_once()


@router.post("/actions/test-digest")
async def trigger_test_digest(ctx: Any = Depends(get_ctx)) -> dict[str, Any]:
    return await ctx.collector.send_digest_now()


@router.get("/archive/status")
async def get_archive_status(ctx: Any = Depends(get_ctx)) -> dict[str, Any]:
    cfg = ctx.db.get_filter_config()
    return ctx.archival.status_summary(cfg)
