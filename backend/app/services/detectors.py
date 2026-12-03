from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from app.models import (
    DiscrepancyLeg,
    DiscrepancyPairItem,
    EventGroupItem,
    FilterConfig,
    LiveBookQuote,
    MarketItem,
    MonotonicityViolationItem,
)

MONTH_MAP = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

# Patterns indicating a cumulative deadline market ("by June 2026", "before 2027", "before Mar 31, 2027")
DEADLINE_BEFORE_YEAR_RE = re.compile(r"\b(?:before|by(?:\s+end\s+of)?)\s+(20\d{2})\b", re.IGNORECASE)
DEADLINE_MONTH_YEAR_RE = re.compile(
    r"\b(?:before|by)\s+(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"(?:\s+(\d{1,2})(?:st|nd|rd|th)?)?(?:,?\s+(20\d{2}))?\b",
    re.IGNORECASE,
)


def parse_iso_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def compute_annualized_irr_pct(
    edge_or_yield: float | None,
    end_date_iso: str | None,
    now: datetime,
) -> float | None:
    """Compute simple annualized return (%) from a price yield or cross-venue edge to expiration."""
    if edge_or_yield is None or edge_or_yield <= 0:
        return None
    end_dt = parse_iso_dt(end_date_iso)
    if end_dt is None:
        return None
    days = (end_dt - now).total_seconds() / 86400.0
    if days < 1.0:
        return None
    irr = (edge_or_yield / days) * 365.0 * 100.0
    return round(min(irr, 9999.0), 1)


def compute_market_holding_irr_pct(
    probability: float | None,
    end_date_iso: str | None,
    now: datetime,
) -> float | None:
    """Implied annualized return of buying the favored side to settlement (1 - max(p, 1-p)) / max(p, 1-p)."""
    if probability is None or probability <= 0.01 or probability >= 0.99:
        return None
    favored_price = max(probability, 1.0 - probability)
    raw_return = (1.0 - favored_price) / favored_price
    return compute_annualized_irr_pct(raw_return, end_date_iso, now)


def compute_snapshot_age_min(
    row: dict[str, Any],
    venue_status: dict[str, dict[str, Any]],
    now: datetime,
) -> float | None:
    """Use coalesce(checked_at, fetched_at, updated_at) with venue census fallback."""
    for field in ("checked_at", "fetched_at", "updated_at"):
        dt = parse_iso_dt(row.get(field))
        if dt is not None:
            return round(max((now - dt).total_seconds() / 60.0, 0.0), 1)
    v_info = venue_status.get(str(row.get("source", "")))
    if v_info:
        dt = parse_iso_dt(v_info.get("checked_at"))
        if dt is not None:
            return round(max((now - dt).total_seconds() / 60.0, 0.0), 1)
    return None


CATEGORY_ALIASES: dict[str, set[str]] = {
    "Tech": {"Tech", "Science and Technology"},
}


def _matches_categories(categories: list[str], allowed: set[str]) -> bool:
    if not allowed:
        return True
    if not categories:
        return False
    expanded = set(allowed)
    for key, aliases in CATEGORY_ALIASES.items():
        if key in allowed:
            expanded.update(aliases)
    return any(c in expanded for c in categories)


def _compute_depth_metric(row: dict[str, Any]) -> tuple[str, float | None]:
    """
    Venue-aware depth representation:
    - Kalshi provides best_bid_size / best_ask_size (contracts/USD) while liquidity is null.
    - Polymarket provides liquidity (USD) while best_bid_size / best_ask_size are null in pdata.
    """
    source = str(row.get("source", "")).lower()
    bid_sz = row.get("best_bid_size")
    ask_sz = row.get("best_ask_size")
    liq = row.get("liquidity")

    if source == "kalshi":
        sizes = [float(x) for x in (bid_sz, ask_sz) if x is not None]
        if len(sizes) == 2:
            depth = min(sizes)
            return "book min", round(depth, 2)
        if len(sizes) == 1:
            return "1-side", round(sizes[0], 2)
        if liq is not None:
            return "liq", round(float(liq), 2)
        return "—", None

    if liq is not None:
        return "liq", round(float(liq), 2)
    sizes = [float(x) for x in (bid_sz, ask_sz) if x is not None]
    if sizes:
        return "book", round(min(sizes), 2)
    return "—", None


def _passes_depth_check(row: dict[str, Any], cfg: FilterConfig) -> bool:
    source = str(row.get("source", "")).lower()
    if source == "kalshi":
        if cfg.kalshi_min_depth_usd <= 0:
            return True
        bid_sz = row.get("best_bid_size")
        ask_sz = row.get("best_ask_size")
        if bid_sz is not None and ask_sz is not None:
            return min(float(bid_sz), float(ask_sz)) >= cfg.kalshi_min_depth_usd
        # If one size is missing on a firm Kalshi row, allow fallback check on available side
        available = [float(x) for x in (bid_sz, ask_sz) if x is not None]
        return bool(available and max(available) >= cfg.kalshi_min_depth_usd)

    if source == "polymarket":
        if cfg.polymarket_min_liquidity_usd <= 0:
            return True
        liq = row.get("liquidity")
        if liq is None:
            return False
        return float(liq) >= cfg.polymarket_min_liquidity_usd

    return True


def to_market_item(
    row: dict[str, Any],
    events_map: dict[tuple[str, str], dict[str, Any]],
    venue_status: dict[str, dict[str, Any]],
    now: datetime,
) -> MarketItem:
    source = str(row.get("source", ""))
    event_id = str(row.get("event_id") or row.get("market_id") or "")
    event = events_map.get((source, event_id)) or {}

    added_dt = parse_iso_dt(row.get("added_at"))
    age_hours = round(max((now - added_dt).total_seconds() / 3600.0, 0.0), 1) if added_dt else None

    end_date = row.get("end_date") or event.get("end_date")
    end_dt = parse_iso_dt(end_date)
    hours_to_end = round((end_dt - now).total_seconds() / 3600.0, 1) if end_dt else None

    depth_label, depth_usd = _compute_depth_metric(row)
    prob = row.get("probability")
    irr_pct = compute_market_holding_irr_pct(prob, end_date, now)

    vol_24h = float(row.get("volume_24hr") or 0.0)
    vol_total = float(row.get("volume_total") if row.get("volume_total") is not None else row.get("volume") or 0.0)
    vol_chg = row.get("volume_24h_change")

    vol_accel_ratio: float | None = None
    if vol_chg is not None and vol_24h > 0:
        prior_24h = max(vol_24h - float(vol_chg), 500.0)
        vol_accel_ratio = round(min(vol_24h / prior_24h, 99.9), 2)

    fresh_vol_share = round(min(vol_24h / max(vol_total, 1.0), 1.0), 3) if vol_total > 0 else None

    norm_24 = row.get("normalized_vol_24hr")
    norm_all = row.get("normalized_volume")
    rank_jump = (
        round(float(norm_24) - float(norm_all), 1)
        if norm_24 is not None and norm_all is not None
        else None
    )

    return MarketItem(
        source=source,
        market_id=str(row.get("market_id") or row.get("id") or ""),
        event_id=event_id,
        event_title=str(row.get("event_title") or event.get("title") or row.get("question") or ""),
        question=str(row.get("question") or ""),
        outcome_label=row.get("outcome_label") or row.get("group_item_title"),
        categories=list(row.get("categories") or event.get("categories") or []),
        countries=list(row.get("countries") or event.get("countries") or []),
        probability=round(float(prob), 4) if prob is not None else None,
        prob_24h_change=round(float(row["prob_24h_change"]), 4) if row.get("prob_24h_change") is not None else None,
        best_bid=row.get("best_bid"),
        best_ask=row.get("best_ask"),
        spread=round(float(row["spread"]), 4) if row.get("spread") is not None else None,
        best_bid_size=row.get("best_bid_size"),
        best_ask_size=row.get("best_ask_size"),
        liquidity=row.get("liquidity"),
        depth_metric_label=depth_label,
        depth_metric_usd=depth_usd,
        quote_tier=row.get("quote_tier"),
        price_basis=row.get("price_basis"),
        volume_24hr=round(vol_24h, 2),
        volume_24h_change=round(float(vol_chg), 2) if vol_chg is not None else None,
        volume_total=round(vol_total, 2),
        open_interest=event.get("open_interest"),
        normalized_vol_24hr=round(float(norm_24), 1) if norm_24 is not None else None,
        normalized_volume=round(float(norm_all), 1) if norm_all is not None else None,
        added_at=row.get("added_at"),
        end_date=end_date,
        tracked_under_24h=bool(row.get("tracked_under_24h")),
        age_hours=age_hours,
        hours_to_end=hours_to_end,
        annualized_irr_pct=irr_pct,
        snapshot_age_min=compute_snapshot_age_min(row, venue_status, now),
        chart_24h=[round(float(x), 4) for x in (row.get("chart_24h") or []) if x is not None][-36:],
        venue_url=row.get("venue_url") or row.get("url") or event.get("venue_url"),
        pdata_url=row.get("pdata_url") or event.get("pdata_url"),
        vol_accel_ratio=vol_accel_ratio,
        fresh_vol_share=fresh_vol_share,
        rank_jump=rank_jump,
    )


def _passes_common_filters(
    item: MarketItem,
    raw_row: dict[str, Any],
    cfg: FilterConfig,
    muted_keys: set[tuple[str, str]],
    search: str = "",
    venue_filter: str | None = None,
) -> bool:
    if (item.source, item.event_id) in muted_keys:
        return False
    allowed_venues = {v.lower() for v in cfg.venues}
    if venue_filter and venue_filter != "all":
        if item.source.lower() != venue_filter.lower():
            return False
    elif allowed_venues and item.source.lower() not in allowed_venues:
        return False

    if not _matches_categories(item.categories, set(cfg.categories)):
        return False

    if search:
        needle = search.strip().lower()
        hay = f"{item.event_title} {item.question} {item.outcome_label or ''}".lower()
        if needle not in hay:
            return False

    return True


def passes_clean_tape(
    item: MarketItem,
    raw_row: dict[str, Any],
    cfg: FilterConfig,
    muted_keys: set[tuple[str, str]],
    search: str = "",
    venue_filter: str | None = None,
) -> bool:
    if not _passes_common_filters(item, raw_row, cfg, muted_keys, search, venue_filter):
        return False
    if cfg.allowed_quote_tiers and (item.quote_tier or "") not in set(cfg.allowed_quote_tiers):
        return False
    if item.probability is None or not (cfg.prob_min <= item.probability <= cfg.prob_max):
        return False
    if item.spread is not None and item.spread > cfg.max_spread + 1e-9:
        return False
    if item.volume_24hr < cfg.min_volume_24hr:
        return False
    if item.hours_to_end is not None and item.hours_to_end < cfg.min_hours_to_end:
        return False
    if not _passes_depth_check(raw_row, cfg):
        return False
    return True


def build_clean_tape(
    raw_markets: list[dict[str, Any]],
    events_map: dict[tuple[str, str], dict[str, Any]],
    cfg: FilterConfig,
    muted_keys: set[tuple[str, str]],
    venue_status: dict[str, dict[str, Any]],
    now: datetime | None = None,
    search: str = "",
    venue_filter: str | None = None,
    sort_by: str = "volume_24hr",
) -> list[EventGroupItem]:
    now = now or datetime.now(timezone.utc)
    grouped: dict[tuple[str, str], list[MarketItem]] = {}

    for row in raw_markets:
        item = to_market_item(row, events_map, venue_status, now)
        if not passes_clean_tape(item, row, cfg, muted_keys, search=search, venue_filter=venue_filter):
            continue
        grouped.setdefault((item.source, item.event_id), []).append(item)

    event_groups: list[EventGroupItem] = []
    for (source, event_id), items in grouped.items():
        items.sort(key=lambda m: m.volume_24hr, reverse=True)
        lead = items[0]
        ev = events_map.get((source, event_id)) or {}
        total_vol_24h = round(sum(m.volume_24hr for m in items), 2)
        vol_changes = [m.volume_24h_change for m in items if m.volume_24h_change is not None]
        total_vol_chg = round(sum(vol_changes), 2) if vol_changes else None
        prob_changes = [abs(m.prob_24h_change) for m in items if m.prob_24h_change is not None]
        max_abs_dp = round(max(prob_changes), 4) if prob_changes else None

        event_groups.append(
            EventGroupItem(
                source=source,
                event_id=event_id,
                title=ev.get("title") or lead.event_title,
                categories=ev.get("categories") or lead.categories,
                countries=ev.get("countries") or lead.countries,
                total_volume_24hr=total_vol_24h,
                total_volume_24h_change=total_vol_chg,
                total_volume=round(float(ev.get("volume_total") or sum(m.volume_total for m in items)), 2),
                open_interest=ev.get("open_interest"),
                max_abs_prob_change=max_abs_dp,
                lead_market=lead,
                markets=items,
                market_count=len(items),
                pdata_url=ev.get("pdata_url") or lead.pdata_url,
                venue_url=ev.get("venue_url") or lead.venue_url,
            )
        )

    if sort_by == "prob_change":
        event_groups.sort(key=lambda g: g.max_abs_prob_change or 0.0, reverse=True)
    elif sort_by == "volume_change":
        event_groups.sort(key=lambda g: g.total_volume_24h_change or 0.0, reverse=True)
    elif sort_by == "irr":
        event_groups.sort(key=lambda g: g.lead_market.annualized_irr_pct or 0.0, reverse=True)
    else:
        event_groups.sort(key=lambda g: g.total_volume_24hr, reverse=True)

    return event_groups


def build_awakening(
    raw_markets: list[dict[str, Any]],
    events_map: dict[tuple[str, str], dict[str, Any]],
    cfg: FilterConfig,
    muted_keys: set[tuple[str, str]],
    venue_status: dict[str, dict[str, Any]],
    now: datetime | None = None,
    search: str = "",
    venue_filter: str | None = None,
) -> list[MarketItem]:
    """
    Detect mature markets experiencing genuine volume acceleration or regime repricing.
    Explicitly excludes brand-new markets (age < awakening_min_age_hours or tracked_under_24h)
    to prevent the `volume_24hr / volume == 1.0` false-positive trap.
    """
    now = now or datetime.now(timezone.utc)
    hits: list[MarketItem] = []

    for row in raw_markets:
        item = to_market_item(row, events_map, venue_status, now)
        if not passes_clean_tape(item, row, cfg, muted_keys, search=search, venue_filter=venue_filter):
            continue
        if item.tracked_under_24h:
            continue
        if item.age_hours is not None and item.age_hours < cfg.awakening_min_age_hours:
            continue

        reasons: list[str] = []
        if (
            item.vol_accel_ratio is not None
            and item.vol_accel_ratio >= cfg.awakening_min_vol_accel_ratio
            and (item.volume_24h_change or 0.0) >= cfg.awakening_min_vol_24h_change
        ):
            reasons.append(f"{item.vol_accel_ratio:.1f}× Vol Accel")

        if (
            item.fresh_vol_share is not None
            and item.fresh_vol_share >= cfg.awakening_min_fresh_share
            and (item.age_hours is None or item.age_hours >= 72.0)
        ):
            reasons.append(f"{int(round(item.fresh_vol_share * 100))}% Lifetime Vol in 24h")

        if item.prob_24h_change is not None and abs(item.prob_24h_change) >= cfg.awakening_min_abs_prob_change:
            sign = "+" if item.prob_24h_change > 0 else ""
            reasons.append(f"{sign}{item.prob_24h_change * 100:.1f}pp Repricing")

        if item.rank_jump is not None and item.rank_jump >= 12.0:
            reasons.append(f"+{item.rank_jump:.0f} Rank Jump")

        # Require at least one real volume or repricing trigger; strong items have 2+
        if not reasons:
            continue
        item.trigger_reasons = reasons
        hits.append(item)

    hits.sort(
        key=lambda m: (
            len(m.trigger_reasons),
            m.vol_accel_ratio or 0.0,
            abs(m.prob_24h_change or 0.0),
            m.volume_24hr,
        ),
        reverse=True,
    )
    return hits


def build_fresh_listings(
    raw_markets: list[dict[str, Any]],
    events_map: dict[tuple[str, str], dict[str, Any]],
    cfg: FilterConfig,
    muted_keys: set[tuple[str, str]],
    venue_status: dict[str, dict[str, Any]],
    now: datetime | None = None,
    search: str = "",
    venue_filter: str | None = None,
) -> list[MarketItem]:
    """Separate research queue for freshly listed markets (<48h) with softer tradability bounds."""
    now = now or datetime.now(timezone.utc)
    items: list[MarketItem] = []

    for row in raw_markets:
        item = to_market_item(row, events_map, venue_status, now)
        if not _passes_common_filters(item, row, cfg, muted_keys, search=search, venue_filter=venue_filter):
            continue

        is_fresh = item.tracked_under_24h or (
            item.age_hours is not None and item.age_hours <= cfg.fresh_max_age_hours
        )
        if not is_fresh:
            continue

        if cfg.fresh_allowed_quote_tiers and (item.quote_tier or "") not in set(cfg.fresh_allowed_quote_tiers):
            continue
        if item.probability is None or not (cfg.fresh_prob_min <= item.probability <= cfg.fresh_prob_max):
            continue
        if item.spread is not None and item.spread > cfg.fresh_max_spread + 1e-9:
            continue
        if item.volume_24hr < cfg.fresh_min_volume_24hr:
            continue
        if item.hours_to_end is not None and item.hours_to_end < 12.0:
            continue

        items.append(item)

    items.sort(key=lambda m: (m.volume_24hr, -(m.age_hours or 999.0)), reverse=True)
    return items


def build_discrepancy_pairs(
    raw_pairs: list[dict[str, Any]],
    raw_markets: list[dict[str, Any]],
    events_map: dict[tuple[str, str], dict[str, Any]],
    cfg: FilterConfig,
    muted_keys: set[tuple[str, str]],
    live_quotes: dict[tuple[str, str], LiveBookQuote] | None = None,
    now: datetime | None = None,
    search: str = "",
) -> list[DiscrepancyPairItem]:
    """Enrich /compare/pairs with category filtering, Δend_date warning, IRR, and live quotes."""
    now = now or datetime.now(timezone.utc)
    live_quotes = live_quotes or {}
    market_by_key = {(str(m.get("source", "")), str(m.get("market_id") or m.get("id") or "")): m for m in raw_markets}
    allowed_cats = set(cfg.categories)

    out: list[DiscrepancyPairItem] = []
    for p in raw_pairs:
        left_raw = p.get("left") or {}
        right_raw = p.get("right") or {}
        if not left_raw or not right_raw:
            continue

        l_src, l_eid, l_mid = str(left_raw["source"]), str(left_raw["event_id"]), str(left_raw["market_id"])
        r_src, r_eid, r_mid = str(right_raw["source"]), str(right_raw["event_id"]), str(right_raw["market_id"])

        if (l_src, l_eid) in muted_keys or (r_src, r_eid) in muted_keys:
            continue

        # Recover categories from local markets/events map
        cats: list[str] = []
        for src, eid, mid in ((l_src, l_eid, l_mid), (r_src, r_eid, r_mid)):
            m = market_by_key.get((src, mid)) or {}
            ev = events_map.get((src, eid)) or {}
            for c in (m.get("categories") or ev.get("categories") or []):
                if c not in cats:
                    cats.append(c)
        if cats and not _matches_categories(cats, allowed_cats):
            continue

        question = str(p.get("question") or left_raw.get("title") or "")
        outcome = p.get("outcome") or left_raw.get("outcome")
        if search and search.strip().lower() not in f"{question} {outcome or ''}".lower():
            continue

        pdata_gap = round(float(p.get("gap") or 0.0), 4)
        l_quote = live_quotes.get((l_src, l_mid))
        r_quote = live_quotes.get((r_src, r_mid))

        live_gap: float | None = None
        live_exec_edge: float | None = None
        cheaper_venue: str | None = None

        l_prob = l_quote.midpoint if (l_quote and not l_quote.error and l_quote.midpoint is not None) else left_raw.get("probability")
        r_prob = r_quote.midpoint if (r_quote and not r_quote.error and r_quote.midpoint is not None) else right_raw.get("probability")

        if l_prob is not None and r_prob is not None:
            cheaper_venue = l_src if float(l_prob) < float(r_prob) else r_src

        if (
            l_quote
            and r_quote
            and not l_quote.error
            and not r_quote.error
            and l_quote.midpoint is not None
            and r_quote.midpoint is not None
        ):
            live_gap = round(abs(l_quote.midpoint - r_quote.midpoint), 4)
            # Executable edge: buy YES on cheaper ask vs sell YES on richer bid
            edges = []
            if l_quote.best_ask is not None and r_quote.best_bid is not None:
                edges.append(r_quote.best_bid - l_quote.best_ask)
            if r_quote.best_ask is not None and l_quote.best_bid is not None:
                edges.append(l_quote.best_bid - r_quote.best_ask)
            if edges:
                live_exec_edge = round(max(edges), 4)

        effective_gap = live_gap if live_gap is not None else pdata_gap
        if effective_gap < cfg.discrepancy_min_gap - 1e-9:
            continue

        l_end = parse_iso_dt(left_raw.get("end_date"))
        r_end = parse_iso_dt(right_raw.get("end_date"))
        end_diff_days: float | None = None
        if l_end and r_end:
            end_diff_days = round(abs((l_end - r_end).total_seconds()) / 86400.0, 1)

        latest_end_iso = None
        if l_end and r_end:
            latest_end_iso = max(l_end, r_end).isoformat()
        elif l_end:
            latest_end_iso = l_end.isoformat()
        elif r_end:
            latest_end_iso = r_end.isoformat()

        days_to_end = None
        if latest_end_iso:
            dt_latest = parse_iso_dt(latest_end_iso)
            if dt_latest:
                days_to_end = round((dt_latest - now).total_seconds() / 86400.0, 1)

        gross_irr = compute_annualized_irr_pct(pdata_gap, latest_end_iso, now)
        live_irr = (
            compute_annualized_irr_pct(live_exec_edge, latest_end_iso, now)
            if live_exec_edge is not None and live_exec_edge > 0
            else compute_annualized_irr_pct(live_gap, latest_end_iso, now)
        )

        l_local = market_by_key.get((l_src, l_mid)) or {}
        r_local = market_by_key.get((r_src, r_mid)) or {}

        out.append(
            DiscrepancyPairItem(
                question=question,
                outcome=outcome,
                categories=cats,
                left=DiscrepancyLeg(
                    source=l_src,
                    event_id=l_eid,
                    market_id=l_mid,
                    title=str(left_raw.get("title") or ""),
                    outcome=left_raw.get("outcome"),
                    probability=left_raw.get("probability"),
                    best_bid=left_raw.get("best_bid"),
                    best_ask=left_raw.get("best_ask"),
                    volume_24hr=float(left_raw.get("volume_24hr") or 0.0),
                    volume=float(left_raw.get("volume") or 0.0),
                    end_date=left_raw.get("end_date"),
                    pdata_url=left_raw.get("url"),
                    venue_url=l_local.get("venue_url"),
                    live_quote=l_quote,
                ),
                right=DiscrepancyLeg(
                    source=r_src,
                    event_id=r_eid,
                    market_id=r_mid,
                    title=str(right_raw.get("title") or ""),
                    outcome=right_raw.get("outcome"),
                    probability=right_raw.get("probability"),
                    best_bid=right_raw.get("best_bid"),
                    best_ask=right_raw.get("best_ask"),
                    volume_24hr=float(right_raw.get("volume_24hr") or 0.0),
                    volume=float(right_raw.get("volume") or 0.0),
                    end_date=right_raw.get("end_date"),
                    pdata_url=right_raw.get("url"),
                    venue_url=r_local.get("venue_url"),
                    live_quote=r_quote,
                ),
                pdata_gap=pdata_gap,
                live_gap=live_gap,
                live_executable_edge=live_exec_edge,
                cheaper_venue=cheaper_venue,
                end_date_diff_days=end_diff_days,
                end_date_warning=bool(end_diff_days is not None and end_diff_days >= 2.0),
                days_to_end=days_to_end,
                gross_irr_pct=gross_irr,
                live_irr_pct=live_irr,
                similarity=round(float(p["similarity"]), 3) if p.get("similarity") is not None else None,
            )
        )

    out.sort(key=lambda x: (x.live_gap if x.live_gap is not None else x.pdata_gap), reverse=True)
    return out


CUMULATIVE_PHRASE_RE = re.compile(r"\b(?:by|before|prior\s+to)\b", re.IGNORECASE)
SURVIVAL_PHRASE_RE = re.compile(
    r"\b(?:continues|continue|remains|remain|lasts|last|holds|stays|survives|through|until)\b",
    re.IGNORECASE,
)
EXPLICIT_MONTH_DAY_YEAR_RE = re.compile(
    r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(20\d{2}))\b",
    re.IGNORECASE,
)
EXPLICIT_MONTH_DAY_RE = re.compile(
    r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"\s+(\d{1,2})(?:st|nd|rd|th)?\b",
    re.IGNORECASE,
)
EXPLICIT_MONTH_YEAR_RE = re.compile(
    r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r",?\s+(20\d{2})\b",
    re.IGNORECASE,
)


def _last_day_of_month(year: int, month: int) -> int:
    import calendar

    return calendar.monthrange(year, month)[1]


def _infer_year_for_month(month: int, end_date_iso: str | None) -> int:
    """Infer calendar year from end_date, accounting for EST-to-UTC midnight Jan 1 rollover on Dec 31."""
    end_dt = parse_iso_dt(end_date_iso)
    if end_dt is None:
        return datetime.now(timezone.utc).year
    if month == 12 and end_dt.month == 1 and end_dt.day <= 3:
        return end_dt.year - 1
    return end_dt.year


def _extract_cumulative_deadline(item: MarketItem) -> datetime | None:
    """
    Extract an explicit monotonically-increasing cumulative deadline date ("happen by/before T").
    Excludes survival/continuation ladders ("continues through T") which are reverse-monotonic.
    """
    combined = f"{item.event_title} {item.question} {item.outcome_label or ''}"
    if SURVIVAL_PHRASE_RE.search(combined):
        return None
    if not CUMULATIVE_PHRASE_RE.search(combined):
        return None

    candidates = [item.outcome_label or "", item.question]
    for text in candidates:
        if not text:
            continue
        m_full = EXPLICIT_MONTH_DAY_YEAR_RE.search(text)
        if m_full:
            month = MONTH_MAP.get(m_full.group(1).lower())
            day = int(m_full.group(2))
            year = int(m_full.group(3))
            if month:
                day = min(max(day, 1), _last_day_of_month(year, month))
                return datetime(year, month, day, tzinfo=timezone.utc)

        m_my = EXPLICIT_MONTH_YEAR_RE.search(text)
        if m_my:
            month = MONTH_MAP.get(m_my.group(1).lower())
            year = int(m_my.group(2))
            if month:
                return datetime(year, month, _last_day_of_month(year, month), tzinfo=timezone.utc)

        m_md = EXPLICIT_MONTH_DAY_RE.search(text)
        if m_md:
            month = MONTH_MAP.get(m_md.group(1).lower())
            day = int(m_md.group(2))
            if month:
                year = _infer_year_for_month(month, item.end_date)
                day = min(max(day, 1), _last_day_of_month(year, month))
                return datetime(year, month, day, tzinfo=timezone.utc)

        m_by_md = DEADLINE_MONTH_YEAR_RE.search(text)
        if m_by_md:
            month = MONTH_MAP.get(m_by_md.group(1).lower())
            day = int(m_by_md.group(2)) if m_by_md.group(2) else None
            year = int(m_by_md.group(3)) if m_by_md.group(3) else None
            if month:
                if year is None:
                    year = _infer_year_for_month(month, item.end_date)
                resolved_day = (
                    min(max(day, 1), _last_day_of_month(year, month))
                    if day is not None
                    else _last_day_of_month(year, month)
                )
                return datetime(year, month, resolved_day, tzinfo=timezone.utc)

        m_yr = DEADLINE_BEFORE_YEAR_RE.search(text)
        if m_yr:
            year = int(m_yr.group(1))
            if "before" in m_yr.group(0).lower():
                return datetime(year, 1, 1, tzinfo=timezone.utc)
            return datetime(year, 12, 31, tzinfo=timezone.utc)

    return None


def detect_date_monotonicity_violations(
    raw_markets: list[dict[str, Any]],
    events_map: dict[tuple[str, str], dict[str, Any]],
    cfg: FilterConfig,
    muted_keys: set[tuple[str, str]],
    venue_status: dict[str, dict[str, Any]],
    now: datetime | None = None,
) -> list[MonotonicityViolationItem]:
    """
    Detect logical deadline violations within cumulative multi-date events:
    if event asks "Will X happen by date T?" and P(T_earlier) > P(T_later) + min_violation.
    """
    now = now or datetime.now(timezone.utc)
    by_event: dict[tuple[str, str], list[tuple[datetime, MarketItem]]] = {}

    for row in raw_markets:
        item = to_market_item(row, events_map, venue_status, now)
        if not _passes_common_filters(item, row, cfg, muted_keys):
            continue
        if item.probability is None or item.quote_tier not in {"firm", "indicative"}:
            continue
        deadline = _extract_cumulative_deadline(item)
        if deadline is None:
            continue
        by_event.setdefault((item.source, item.event_id), []).append((deadline, item))

    violations: list[MonotonicityViolationItem] = []
    for (source, event_id), entries in by_event.items():
        if len(entries) < 2:
            continue
        # Deduplicate same deadline, keeping highest-volume market per date
        by_date: dict[datetime, MarketItem] = {}
        for dl, m in entries:
            if dl not in by_date or m.volume_24hr > by_date[dl].volume_24hr:
                by_date[dl] = m
        ordered = sorted(by_date.items(), key=lambda pair: pair[0])
        if len(ordered) < 2:
            continue

        ev = events_map.get((source, event_id)) or {}
        for i in range(len(ordered)):
            dl_early, m_early = ordered[i]
            for j in range(i + 1, len(ordered)):
                dl_late, m_late = ordered[j]
                if (dl_late - dl_early).days < 1:
                    continue
                assert m_early.probability is not None and m_late.probability is not None
                diff = m_early.probability - m_late.probability
                if diff >= cfg.monotonicity_min_violation - 1e-9:
                    violations.append(
                        MonotonicityViolationItem(
                            source=source,
                            event_id=event_id,
                            event_title=ev.get("title") or m_early.event_title,
                            categories=ev.get("categories") or m_early.categories,
                            earlier_market=m_early,
                            later_market=m_late,
                            earlier_deadline=dl_early.strftime("%Y-%m-%d"),
                            later_deadline=dl_late.strftime("%Y-%m-%d"),
                            violation_pp=round(diff * 100.0, 2),
                            pdata_url=ev.get("pdata_url") or m_early.pdata_url,
                        )
                    )

    violations.sort(key=lambda v: v.violation_pp, reverse=True)
    return violations
