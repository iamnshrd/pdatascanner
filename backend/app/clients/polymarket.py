from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

import httpx

from app.db import Database
from app.models import LiveBookQuote

logger = logging.getLogger(__name__)

GAMMA_BASE = "https://gamma-api.polymarket.com"
CLOB_BASE = "https://clob.polymarket.com"


class PolymarketLiveClient:
    """Fetches real-time top-of-book quotes from Polymarket Gamma + CLOB APIs."""

    def __init__(self, db: Database, timeout: float = 10.0) -> None:
        self.db = db
        self.timeout = timeout

    async def _resolve_yes_token_id(self, client: httpx.AsyncClient, market_id: str) -> tuple[str | None, dict[str, Any]]:
        cached = self.db.get_cached_token(market_id)
        if cached:
            return cached, {}

        resp = await client.get(f"{GAMMA_BASE}/markets/{market_id}")
        resp.raise_for_status()
        data = resp.json()
        raw_tokens = data.get("clobTokenIds")
        tokens: list[str] = []
        if isinstance(raw_tokens, str):
            try:
                tokens = json.loads(raw_tokens)
            except json.JSONDecodeError:
                tokens = []
        elif isinstance(raw_tokens, list):
            tokens = [str(t) for t in raw_tokens]

        if not tokens:
            return None, data
        yes_token = str(tokens[0])
        no_token = str(tokens[1]) if len(tokens) > 1 else None
        self.db.set_cached_token(market_id, yes_token, no_token)
        return yes_token, data

    async def fetch_live_book(self, market_id: str) -> LiveBookQuote:
        now_iso = datetime.now(timezone.utc).isoformat()
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                yes_token, gamma_data = await self._resolve_yes_token_id(client, market_id)
                if not yes_token:
                    return LiveBookQuote(
                        source="polymarket",
                        market_id=market_id,
                        fetched_at=now_iso,
                        error="Could not resolve Polymarket clobTokenId",
                    )

                book_resp = await client.get(f"{CLOB_BASE}/book", params={"token_id": yes_token})
                book_resp.raise_for_status()
                book = book_resp.json()

            bids = book.get("bids") or []
            asks = book.get("asks") or []

            # CLOB asks can be returned in descending order — always take exact max(bid) and min(ask).
            best_bid: float | None = None
            bid_contracts: float | None = None
            bid_size_usd: float | None = None
            if bids:
                best_bid_level = max(bids, key=lambda x: float(x["price"]))
                best_bid = float(best_bid_level["price"])
                bid_contracts = float(best_bid_level["size"])
                bid_size_usd = round(best_bid * bid_contracts, 2)

            best_ask: float | None = None
            ask_contracts: float | None = None
            ask_size_usd: float | None = None
            if asks:
                best_ask_level = min(asks, key=lambda x: float(x["price"]))
                best_ask = float(best_ask_level["price"])
                ask_contracts = float(best_ask_level["size"])
                ask_size_usd = round(best_ask * ask_contracts, 2)

            midpoint: float | None = None
            spread: float | None = None
            if best_bid is not None and best_ask is not None:
                midpoint = round((best_bid + best_ask) / 2.0, 4)
                spread = round(max(best_ask - best_bid, 0.0), 4)

            last_trade = book.get("last_trade_price")
            last_trade_price = float(last_trade) if last_trade not in (None, "") else None

            return LiveBookQuote(
                source="polymarket",
                market_id=market_id,
                best_bid=best_bid,
                best_ask=best_ask,
                midpoint=midpoint,
                spread=spread,
                bid_size_usd=bid_size_usd,
                ask_size_usd=ask_size_usd,
                bid_contracts=round(bid_contracts, 2) if bid_contracts is not None else None,
                ask_contracts=round(ask_contracts, 2) if ask_contracts is not None else None,
                last_trade_price=last_trade_price,
                venue_status="active" if gamma_data.get("active", True) else "inactive",
                fetched_at=now_iso,
            )
        except Exception as exc:
            logger.warning("Polymarket live book failed for %s: %s", market_id, exc)
            return LiveBookQuote(
                source="polymarket",
                market_id=market_id,
                fetched_at=now_iso,
                error=str(exc),
            )
