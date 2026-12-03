from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

import httpx

from app.models import LiveBookQuote

logger = logging.getLogger(__name__)

KALSHI_BASE = "https://api.elections.kalshi.com/trade-api/v2"


def _parse_float(val: Any) -> float | None:
    if val in (None, ""):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


class KalshiLiveClient:
    """Fetches real-time top-of-book quotes from Kalshi public market & orderbook endpoints."""

    def __init__(self, timeout: float = 10.0) -> None:
        self.timeout = timeout

    async def fetch_live_book(self, ticker: str) -> LiveBookQuote:
        now_iso = datetime.now(timezone.utc).isoformat()
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                market_resp = await client.get(f"{KALSHI_BASE}/markets/{ticker}")
                market_resp.raise_for_status()
                market = market_resp.json().get("market") or {}

                ob_resp = await client.get(
                    f"{KALSHI_BASE}/markets/{ticker}/orderbook",
                    params={"depth": 5},
                )
                ob_resp.raise_for_status()
                ob_json = ob_resp.json()

            # Parse 2026 Kalshi fixed-point dollar orderbook_fp (with fallback to legacy cent arrays)
            ob_fp = ob_json.get("orderbook_fp") or {}
            yes_levels = ob_fp.get("yes_dollars") or []
            no_levels = ob_fp.get("no_dollars") or []

            best_bid: float | None = None
            bid_contracts: float | None = None
            bid_size_usd: float | None = None
            if yes_levels:
                top_yes = max(yes_levels, key=lambda x: float(x[0]))
                best_bid = round(float(top_yes[0]), 4)
                bid_contracts = round(float(top_yes[1]), 2)
                bid_size_usd = round(best_bid * bid_contracts, 2)

            # In Kalshi binary books, buying YES hits the resting NO bids at (1 - no_bid_price).
            best_ask: float | None = None
            ask_contracts: float | None = None
            ask_size_usd: float | None = None
            if no_levels:
                top_no = max(no_levels, key=lambda x: float(x[0]))
                best_no_bid = float(top_no[0])
                best_ask = round(max(1.0 - best_no_bid, 0.0), 4)
                ask_contracts = round(float(top_no[1]), 2)
                ask_size_usd = round(best_ask * ask_contracts, 2)

            # Fallback to market summary dollar quotes if orderbook side is empty
            if best_bid is None:
                m_bid = _parse_float(market.get("yes_bid_dollars"))
                if m_bid is not None and m_bid > 0:
                    best_bid = round(m_bid, 4)
            if best_ask is None:
                m_ask = _parse_float(market.get("yes_ask_dollars"))
                if m_ask is not None and m_ask > 0:
                    best_ask = round(m_ask, 4)

            midpoint: float | None = None
            spread: float | None = None
            if best_bid is not None and best_ask is not None:
                midpoint = round((best_bid + best_ask) / 2.0, 4)
                spread = round(max(best_ask - best_bid, 0.0), 4)

            last_trade_price = _parse_float(market.get("last_price_dollars"))
            if last_trade_price is None and market.get("last_price") is not None:
                last_trade_price = round(float(market["last_price"]) / 100.0, 4)

            return LiveBookQuote(
                source="kalshi",
                market_id=ticker,
                best_bid=best_bid,
                best_ask=best_ask,
                midpoint=midpoint,
                spread=spread,
                bid_size_usd=bid_size_usd,
                ask_size_usd=ask_size_usd,
                bid_contracts=bid_contracts,
                ask_contracts=ask_contracts,
                last_trade_price=last_trade_price,
                venue_status=market.get("status"),
                fetched_at=now_iso,
            )
        except Exception as exc:
            logger.warning("Kalshi live book failed for %s: %s", ticker, exc)
            return LiveBookQuote(
                source="kalshi",
                market_id=ticker,
                fetched_at=now_iso,
                error=str(exc),
            )
