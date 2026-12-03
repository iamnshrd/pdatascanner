from __future__ import annotations

import asyncio
import gzip
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator

import httpx

from app.config import settings

logger = logging.getLogger(__name__)


class PDataClient:
    """Async REST & bulk export client for https://api.pdata.world."""

    def __init__(
        self,
        base_url: str | None = None,
        user_agent: str | None = None,
        timeout: float = 20.0,
    ) -> None:
        self.base_url = (base_url or settings.pdata_base_url).rstrip("/")
        self.headers = {
            "User-Agent": user_agent or settings.pdata_user_agent,
            "Accept": "application/json",
        }
        self.timeout = timeout

    async def _get_json(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        clean_params = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
        async with httpx.AsyncClient(headers=self.headers, timeout=self.timeout) as client:
            for attempt in range(3):
                resp = await client.get(url, params=clean_params)
                if resp.status_code in (429, 503):
                    retry_after = float(resp.headers.get("Retry-After", str(1.5 * (attempt + 1))))
                    logger.warning("pdata %s returned %s, sleeping %.1fs", path, resp.status_code, retry_after)
                    await asyncio.sleep(min(retry_after, 15.0))
                    continue
                resp.raise_for_status()
                return resp.json()
            resp.raise_for_status()
            return {}

    async def fetch_status(self) -> dict[str, Any]:
        return await self._get_json("/api/v1/status")

    async def fetch_events(
        self,
        sources: list[str],
        categories: list[str],
        hide_price_derivatives: bool = True,
        max_pages: int = 6,
        page_size: int = 100,
    ) -> list[dict[str, Any]]:
        collected: list[dict[str, Any]] = []
        source_param = ",".join(sources)
        cat_param = ",".join(categories) if categories else None
        for page in range(1, max_pages + 1):
            payload = await self._get_json(
                "/api/v1/events",
                {
                    "source": source_param,
                    "active": "true",
                    "closed": "false",
                    "categories": cat_param,
                    "hide_price_derivatives": "true" if hide_price_derivatives else "false",
                    "sort": "-volume_24hr",
                    "page": page,
                    "page_size": page_size,
                },
            )
            rows = payload.get("events") or payload.get("data") or payload.get("items") or []
            if not rows:
                break
            collected.extend(rows)
            if len(rows) < page_size:
                break
        return collected

    async def fetch_markets(
        self,
        sources: list[str],
        categories: list[str],
        hide_price_derivatives: bool = True,
        volume_pages: int = 8,
        fresh_pages: int = 3,
        fresh_max_age_hours: float = 48.0,
        page_size: int = 100,
    ) -> list[dict[str, Any]]:
        """Fetch top open markets by volume AND fresh listings (<48h) with deduplication."""
        by_key: dict[tuple[str, str], dict[str, Any]] = {}
        source_param = ",".join(sources)
        cat_param = ",".join(categories) if categories else None

        # 1. Top active open markets by 24h volume
        for page in range(1, volume_pages + 1):
            payload = await self._get_json(
                "/api/v1/markets",
                {
                    "source": source_param,
                    "active": "true",
                    "closed": "false",
                    "categories": cat_param,
                    "hide_price_derivatives": "true" if hide_price_derivatives else "false",
                    "sort": "-volume_24hr",
                    "page": page,
                    "page_size": page_size,
                },
            )
            rows = payload.get("markets") or payload.get("data") or payload.get("items") or []
            if not rows:
                break
            for r in rows:
                key = (str(r.get("source", "")), str(r.get("id", "")))
                if key[0] and key[1]:
                    by_key[key] = r
            if len(rows) < page_size:
                break

        # 2. Freshly listed markets (so low-volume new listings are never missed by volume pagination)
        created_after = (
            datetime.now(timezone.utc) - timedelta(hours=fresh_max_age_hours)
        ).strftime("%Y-%m-%dT%H:%M:%SZ")
        for page in range(1, fresh_pages + 1):
            payload = await self._get_json(
                "/api/v1/markets",
                {
                    "source": source_param,
                    "active": "true",
                    "closed": "false",
                    "categories": cat_param,
                    "hide_price_derivatives": "true" if hide_price_derivatives else "false",
                    "created_after": created_after,
                    "sort": "-volume_24hr",
                    "page": page,
                    "page_size": page_size,
                },
            )
            rows = payload.get("markets") or payload.get("data") or payload.get("items") or []
            if not rows:
                break
            for r in rows:
                key = (str(r.get("source", "")), str(r.get("id", "")))
                if key[0] and key[1] and key not in by_key:
                    by_key[key] = r
            if len(rows) < page_size:
                break

        return list(by_key.values())

    async def fetch_compare_pairs(
        self,
        left: str = "polymarket",
        right: str = "kalshi",
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        payload = await self._get_json(
            "/api/v1/compare/pairs",
            {"left": left, "right": right, "limit": limit},
        )
        return payload.get("pairs") or payload.get("data") or payload.get("items") or []

    async def fetch_similar_events(
        self,
        source: str,
        event_id: str,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        payload = await self._get_json(
            f"/api/v1/events/{source}/{event_id}/similar",
            {"limit": limit},
        )
        return payload.get("similar") or []

    async def stream_resolved_bulk(
        self,
        sources: set[str] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Stream nightly bulk resolved-markets-latest.jsonl.gz (only invoked when ARCHIVE_ENABLED=true)."""
        url = f"{self.base_url}/bulk/resolved-markets-latest.jsonl.gz"
        async with httpx.AsyncClient(headers=self.headers, timeout=120.0) as client:
            async with client.stream("GET", url) as resp:
                resp.raise_for_status()
                raw_bytes = await resp.aread()
        with gzip.GzipFile(fileobj=_BytesBuffer(raw_bytes)) as gz:
            first_line = True
            for raw_line in gz:
                if first_line:
                    first_line = False  # line 1 is JSON manifest
                    continue
                if not raw_line.strip():
                    continue
                rec = json.loads(raw_line)
                if sources and rec.get("source") not in sources:
                    continue
                yield rec


class _BytesBuffer:
    """Minimal read wrapper for gzip.GzipFile over bytes."""

    def __init__(self, data: bytes) -> None:
        import io

        self._bio = io.BytesIO(data)

    def read(self, size: int = -1) -> bytes:
        return self._bio.read(size)

    def seek(self, offset: int, whence: int = 0) -> int:
        return self._bio.seek(offset, whence)

    def tell(self) -> int:
        return self._bio.tell()
