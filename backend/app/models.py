from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field

ALL_CATEGORIES: list[str] = [
    "Politics",
    "Elections",
    "Economy",
    "Finance",
    "Business",
    "Tech",
    "World",
    "Commodities",
    "Culture",
    "Health",
    "Climate",
    "Mentions",
    "Other",
    "Sports",
    "Crypto",
    "Prices",
]

DEFAULT_INCLUDED_CATEGORIES: list[str] = [
    "Politics",
    "Elections",
    "Economy",
    "Finance",
    "Business",
    "Tech",
    "World",
    "Commodities",
    "Culture",
    "Health",
]

CORE_VENUES: list[str] = ["polymarket", "kalshi"]


class FilterConfig(BaseModel):
    """User-configurable radar filters, alert thresholds, and digest settings."""

    preset_name: Literal["strict", "balanced", "wide", "custom"] = "balanced"
    venues: list[str] = Field(default_factory=lambda: list(CORE_VENUES))
    categories: list[str] = Field(default_factory=lambda: list(DEFAULT_INCLUDED_CATEGORIES))
    hide_price_derivatives: bool = True

    # Clean Tape & Awakening tradability defaults
    allowed_quote_tiers: list[str] = Field(default_factory=lambda: ["firm"])
    prob_min: float = Field(default=0.07, ge=0.0, le=1.0)
    prob_max: float = Field(default=0.93, ge=0.0, le=1.0)
    max_spread: float = Field(default=0.04, ge=0.0, le=1.0)
    min_volume_24hr: float = Field(default=25_000.0, ge=0.0)
    kalshi_min_depth_usd: float = Field(default=300.0, ge=0.0)
    polymarket_min_liquidity_usd: float = Field(default=2_000.0, ge=0.0)
    min_hours_to_end: float = Field(default=48.0, ge=0.0)

    # Awakening detector thresholds (mature markets only)
    awakening_min_age_hours: float = Field(default=48.0, ge=0.0)
    awakening_min_vol_accel_ratio: float = Field(default=1.8, ge=1.0)
    awakening_min_vol_24h_change: float = Field(default=15_000.0, ge=0.0)
    awakening_min_fresh_share: float = Field(default=0.18, ge=0.0, le=1.0)
    awakening_min_abs_prob_change: float = Field(default=0.05, ge=0.0, le=1.0)

    # Fresh Listings defaults (softer than mature markets)
    fresh_max_age_hours: float = Field(default=48.0, ge=1.0)
    fresh_min_volume_24hr: float = Field(default=2_000.0, ge=0.0)
    fresh_allowed_quote_tiers: list[str] = Field(default_factory=lambda: ["firm", "indicative"])
    fresh_prob_min: float = Field(default=0.05, ge=0.0, le=1.0)
    fresh_prob_max: float = Field(default=0.95, ge=0.0, le=1.0)
    fresh_max_spread: float = Field(default=0.08, ge=0.0, le=1.0)

    # Discrepancy & Monotonicity
    discrepancy_min_gap: float = Field(default=0.04, ge=0.0, le=1.0)
    monotonicity_min_violation: float = Field(default=0.03, ge=0.0, le=1.0)

    # Telegram alert tuning
    tg_awakening_enabled: bool = True
    tg_awakening_min_vol_24hr: float = Field(default=50_000.0, ge=0.0)
    tg_awakening_min_vol_accel_ratio: float = Field(default=2.2, ge=1.0)
    tg_awakening_min_abs_prob_change: float = Field(default=0.06, ge=0.0, le=1.0)
    tg_cooldown_hours: float = Field(default=5.0, ge=0.5)
    tg_digest_enabled: bool = True
    tg_digest_times: list[str] = Field(default_factory=lambda: ["09:00", "20:00"])
    tg_timezone: str = "Europe/Moscow"

    # Archival data collection flag (architected, OFF by default)
    archive_enabled: bool = False
    gdrive_upload_enabled: bool = False


def get_preset_config(name: Literal["strict", "balanced", "wide"]) -> FilterConfig:
    """Return canonical preset filter configurations."""
    if name == "strict":
        return FilterConfig(
            preset_name="strict",
            allowed_quote_tiers=["firm"],
            prob_min=0.10,
            prob_max=0.90,
            max_spread=0.03,
            min_volume_24hr=50_000.0,
            kalshi_min_depth_usd=500.0,
            polymarket_min_liquidity_usd=5_000.0,
            min_hours_to_end=72.0,
            awakening_min_vol_accel_ratio=2.2,
            awakening_min_vol_24h_change=30_000.0,
            awakening_min_abs_prob_change=0.06,
            fresh_min_volume_24hr=5_000.0,
            fresh_allowed_quote_tiers=["firm"],
            discrepancy_min_gap=0.05,
        )
    if name == "wide":
        return FilterConfig(
            preset_name="wide",
            allowed_quote_tiers=["firm", "indicative"],
            prob_min=0.04,
            prob_max=0.96,
            max_spread=0.08,
            min_volume_24hr=5_000.0,
            kalshi_min_depth_usd=100.0,
            polymarket_min_liquidity_usd=500.0,
            min_hours_to_end=24.0,
            awakening_min_vol_accel_ratio=1.4,
            awakening_min_vol_24h_change=5_000.0,
            awakening_min_fresh_share=0.12,
            awakening_min_abs_prob_change=0.03,
            fresh_min_volume_24hr=500.0,
            fresh_allowed_quote_tiers=["firm", "indicative", "thin"],
            discrepancy_min_gap=0.03,
        )
    # Default: balanced (matches user-approved strict Clean Tape + softer Fresh Listings)
    return FilterConfig(preset_name="balanced")


class LiveBookQuote(BaseModel):
    """Direct real-time order-book snapshot from Polymarket CLOB or Kalshi."""

    source: str
    market_id: str
    best_bid: float | None = None
    best_ask: float | None = None
    midpoint: float | None = None
    spread: float | None = None
    bid_size_usd: float | None = None
    ask_size_usd: float | None = None
    bid_contracts: float | None = None
    ask_contracts: float | None = None
    last_trade_price: float | None = None
    venue_status: str | None = None
    fetched_at: str
    error: str | None = None


class MarketItem(BaseModel):
    """Normalized market row returned to the UI across radar screens."""

    source: str
    market_id: str
    event_id: str
    event_title: str
    question: str
    outcome_label: str | None = None
    categories: list[str] = Field(default_factory=list)
    countries: list[str] = Field(default_factory=list)
    probability: float | None = None
    prob_24h_change: float | None = None
    best_bid: float | None = None
    best_ask: float | None = None
    spread: float | None = None
    best_bid_size: float | None = None
    best_ask_size: float | None = None
    liquidity: float | None = None
    depth_metric_label: str = "—"
    depth_metric_usd: float | None = None
    quote_tier: str | None = None
    price_basis: str | None = None
    volume_24hr: float = 0.0
    volume_24h_change: float | None = None
    volume_total: float = 0.0
    open_interest: float | None = None
    normalized_vol_24hr: float | None = None
    normalized_volume: float | None = None
    added_at: str | None = None
    end_date: str | None = None
    tracked_under_24h: bool = False
    age_hours: float | None = None
    hours_to_end: float | None = None
    annualized_irr_pct: float | None = None
    snapshot_age_min: float | None = None
    chart_24h: list[float] = Field(default_factory=list)
    venue_url: str | None = None
    pdata_url: str | None = None
    # Awakening extras
    vol_accel_ratio: float | None = None
    fresh_vol_share: float | None = None
    rank_jump: float | None = None
    trigger_reasons: list[str] = Field(default_factory=list)
    # Optional attached live quote
    live_quote: LiveBookQuote | None = None


class EventGroupItem(BaseModel):
    """Event-level aggregation used by Clean Tape to prevent correlated duplication."""

    source: str
    event_id: str
    title: str
    categories: list[str] = Field(default_factory=list)
    countries: list[str] = Field(default_factory=list)
    total_volume_24hr: float = 0.0
    total_volume_24h_change: float | None = None
    total_volume: float = 0.0
    open_interest: float | None = None
    max_abs_prob_change: float | None = None
    lead_market: MarketItem
    markets: list[MarketItem] = Field(default_factory=list)
    market_count: int = 0
    pdata_url: str | None = None
    venue_url: str | None = None


class DiscrepancyLeg(BaseModel):
    source: str
    event_id: str
    market_id: str
    title: str
    outcome: str | None = None
    probability: float | None = None
    best_bid: float | None = None
    best_ask: float | None = None
    volume_24hr: float = 0.0
    volume: float = 0.0
    end_date: str | None = None
    pdata_url: str | None = None
    venue_url: str | None = None
    live_quote: LiveBookQuote | None = None


class DiscrepancyPairItem(BaseModel):
    question: str
    outcome: str | None = None
    categories: list[str] = Field(default_factory=list)
    left: DiscrepancyLeg
    right: DiscrepancyLeg
    pdata_gap: float
    live_gap: float | None = None
    live_executable_edge: float | None = None
    cheaper_venue: str | None = None
    end_date_diff_days: float | None = None
    end_date_warning: bool = False
    days_to_end: float | None = None
    gross_irr_pct: float | None = None
    live_irr_pct: float | None = None
    similarity: float | None = None


class MonotonicityViolationItem(BaseModel):
    """Logical inequality violation where P(earlier deadline) > P(later deadline)."""

    source: str
    event_id: str
    event_title: str
    categories: list[str] = Field(default_factory=list)
    earlier_market: MarketItem
    later_market: MarketItem
    earlier_deadline: str
    later_deadline: str
    violation_pp: float
    pdata_url: str | None = None


class MuteEventRequest(BaseModel):
    source: str
    event_id: str
    title: str = ""
    reason: str = ""


class LiveBookRequest(BaseModel):
    source: Literal["polymarket", "kalshi"]
    market_id: str
    force_refresh: bool = True
