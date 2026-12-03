from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone

from app.clients.kalshi import KalshiLiveClient
from app.clients.polymarket import PolymarketLiveClient
from app.db import Database
from app.models import LiveBookQuote


class LiveBookVerifier:
    """Unified live order-book verifier with concurrency throttling and short TTL cache."""

    def __init__(self, db: Database, cache_ttl_s: float = 30.0, max_concurrency: int = 6) -> None:
        self.polymarket = PolymarketLiveClient(db=db)
        self.kalshi = KalshiLiveClient()
        self.cache_ttl_s = cache_ttl_s
        self._sem = asyncio.Semaphore(max_concurrency)
        self._cache: dict[tuple[str, str], tuple[float, LiveBookQuote]] = {}

    async def get_quote(
        self,
        source: str,
        market_id: str,
        force_refresh: bool = False,
    ) -> LiveBookQuote:
        key = (source.lower(), str(market_id))
        now = time.monotonic()
        if not force_refresh and key in self._cache:
            ts, cached = self._cache[key]
            if now - ts < self.cache_ttl_s:
                return cached

        async with self._sem:
            if key[0] == "polymarket":
                quote = await self.polymarket.fetch_live_book(key[1])
            elif key[0] == "kalshi":
                quote = await self.kalshi.fetch_live_book(key[1])
            else:
                quote = LiveBookQuote(
                    source=key[0],
                    market_id=key[1],
                    fetched_at=datetime.now(timezone.utc).isoformat(),
                    error=f"Live book verification is not configured for venue '{key[0]}'",
                )

        if not quote.error:
            self._cache[key] = (time.monotonic(), quote)
        return quote

    async def get_quotes_batch(
        self,
        keys: list[tuple[str, str]],
        force_refresh: bool = False,
    ) -> dict[tuple[str, str], LiveBookQuote]:
        unique = list(dict.fromkeys((s.lower(), str(m)) for s, m in keys))
        results = await asyncio.gather(
            *(self.get_quote(s, m, force_refresh=force_refresh) for s, m in unique)
        )
        return dict(zip(unique, results))
