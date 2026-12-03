from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.clients.gdrive import GDriveUploader
from app.clients.live_book import LiveBookVerifier
from app.clients.pdata import PDataClient
from app.config import settings
from app.db import Database, utc_now_iso
from app.models import CORE_VENUES, FilterConfig, LiveBookQuote, MarketItem

logger = logging.getLogger(__name__)

PAPER_TAPE_HORIZONS: list[tuple[str, timedelta]] = [
    ("T+30m", timedelta(minutes=30)),
    ("T+2h", timedelta(hours=2)),
    ("T+24h", timedelta(hours=24)),
    ("T+72h", timedelta(hours=72)),
]


def _snapshot_dedup_hash(row: dict[str, Any]) -> str:
    payload = "|".join(
        str(row.get(k))
        for k in (
            "changed_at",
            "probability",
            "best_bid",
            "best_ask",
            "spread",
            "volume_24hr",
            "quote_tier",
        )
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


class ArchivalPipeline:
    """
    Fully architected historical data collection, forward paper-tape, resolved bulk sync,
    ZSTD Parquet export, and verified Google Drive upload pipeline.

    IMPORTANT: Completely inactive (strict NO-OP) unless BOTH env/settings enable
    `archive_enabled=True`. By default `ARCHIVE_ENABLED=false`, so zero snapshots,
    zero paper-tape records, and zero Drive uploads occur until explicitly turned on.
    """

    def __init__(
        self,
        db: Database,
        pdata: PDataClient,
        live_book: LiveBookVerifier,
        gdrive: GDriveUploader,
        parquet_dir: str | Path | None = None,
    ) -> None:
        self.db = db
        self.pdata = pdata
        self.live_book = live_book
        self.gdrive = gdrive
        self.parquet_dir = Path(parquet_dir or settings.parquet_dir)

    def is_enabled(self, cfg: FilterConfig | None = None) -> bool:
        effective = cfg or self.db.get_filter_config()
        return bool(settings.archive_enabled or effective.archive_enabled)

    def is_gdrive_enabled(self, cfg: FilterConfig | None = None) -> bool:
        effective = cfg or self.db.get_filter_config()
        return bool(self.is_enabled(effective) and (settings.gdrive_upload_enabled or effective.gdrive_upload_enabled))

    def status_summary(self, cfg: FilterConfig | None = None) -> dict[str, Any]:
        counts = self.db.get_archive_table_counts()
        with self.db.connect() as conn:
            last_run = conn.execute("SELECT * FROM archive_runs ORDER BY id DESC LIMIT 1").fetchone()
        return {
            "archive_enabled": self.is_enabled(cfg),
            "gdrive_upload_enabled": self.is_gdrive_enabled(cfg),
            "local_retention_days": settings.local_retention_days,
            "db_size_mb": round(self.db.get_db_size_bytes() / (1024 * 1024), 2),
            "table_counts": counts,
            "gdrive_readiness": self.gdrive.readiness(),
            "last_archive_run": dict(last_run) if last_run else None,
            "note": (
                "Data collection is architected and ready, currently disabled by default (ARCHIVE_ENABLED=false)."
                if not self.is_enabled(cfg)
                else "Data collection is active."
            ),
        }

    # --- 1. Deduplicated Market Snapshots ---
    def record_snapshots_if_enabled(
        self,
        markets: list[dict[str, Any]],
        events_map: dict[tuple[str, str], dict[str, Any]],
        cfg: FilterConfig,
    ) -> int:
        if not self.is_enabled(cfg):
            return 0
        now = utc_now_iso()
        inserted = 0
        with self.db.connect() as conn:
            # Fetch latest dedup hash per (source, market_id)
            latest_rows = conn.execute(
                """
                SELECT s.source, s.market_id, s.dedup_hash
                FROM market_snapshots s
                INNER JOIN (
                    SELECT source, market_id, MAX(id) AS max_id
                    FROM market_snapshots
                    GROUP BY source, market_id
                ) latest ON s.id = latest.max_id
                """
            ).fetchall()
            latest_hash = {(r["source"], r["market_id"]): r["dedup_hash"] for r in latest_rows}

            batch = []
            for m in markets:
                src = str(m.get("source", ""))
                mid = str(m.get("market_id") or m.get("id") or "")
                eid = str(m.get("event_id") or mid)
                if not src or not mid:
                    continue
                h = _snapshot_dedup_hash(m)
                if latest_hash.get((src, mid)) == h:
                    continue
                ev = events_map.get((src, eid)) or {}
                batch.append(
                    (
                        now,
                        src,
                        mid,
                        eid,
                        m.get("probability"),
                        m.get("best_bid"),
                        m.get("best_ask"),
                        m.get("spread"),
                        m.get("best_bid_size"),
                        m.get("best_ask_size"),
                        m.get("liquidity"),
                        m.get("quote_tier"),
                        m.get("price_basis"),
                        m.get("volume_24hr"),
                        m.get("volume_24h_change"),
                        m.get("volume_total") if m.get("volume_total") is not None else m.get("volume"),
                        m.get("prob_24h_change"),
                        ev.get("open_interest"),
                        m.get("changed_at"),
                        h,
                    )
                )
            if batch:
                conn.executemany(
                    """
                    INSERT INTO market_snapshots (
                        snapshot_ts, source, market_id, event_id, probability, best_bid, best_ask,
                        spread, best_bid_size, best_ask_size, liquidity, quote_tier, price_basis,
                        volume_24hr, volume_24h_change, volume_total, prob_24h_change,
                        open_interest, changed_at, dedup_hash
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    batch,
                )
                inserted = len(batch)
        return inserted

    # --- 2. Signal Logger + Forward Paper-Tape Scheduler ---
    def record_signal_and_schedule_paper_tape(
        self,
        signal_type: str,
        item: MarketItem,
        live_quote: LiveBookQuote | None,
        cfg: FilterConfig,
    ) -> int | None:
        if not self.is_enabled(cfg):
            return None
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        with self.db.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO signals_log (
                    created_at, signal_type, source, event_id, market_id, event_title, question,
                    trigger_reasons_json, pdata_prob, pdata_vol_24hr, live_bid, live_ask,
                    live_spread, live_bid_size_usd, live_ask_size_usd, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now_iso,
                    signal_type,
                    item.source,
                    item.event_id,
                    item.market_id,
                    item.event_title,
                    item.question,
                    json.dumps(item.trigger_reasons),
                    item.probability,
                    item.volume_24hr,
                    live_quote.best_bid if live_quote else None,
                    live_quote.best_ask if live_quote else None,
                    live_quote.spread if live_quote else None,
                    live_quote.bid_size_usd if live_quote else None,
                    live_quote.ask_size_usd if live_quote else None,
                    item.model_dump_json(),
                ),
            )
            signal_id = int(cur.lastrowid)
            conn.executemany(
                """
                INSERT INTO paper_tape_checks (signal_id, horizon_label, due_at, status)
                VALUES (?, ?, ?, 'pending')
                """,
                [
                    (signal_id, label, (now_dt + delta).isoformat())
                    for label, delta in PAPER_TAPE_HORIZONS
                ],
            )
        return signal_id

    async def process_due_paper_tape_checks(self, cfg: FilterConfig | None = None) -> int:
        if not self.is_enabled(cfg):
            return 0
        now_iso = utc_now_iso()
        with self.db.connect() as conn:
            due = conn.execute(
                """
                SELECT p.id, p.signal_id, s.source, s.market_id
                FROM paper_tape_checks p
                JOIN signals_log s ON s.id = p.signal_id
                WHERE p.status = 'pending' AND p.due_at <= ?
                ORDER BY p.due_at ASC
                LIMIT 25
                """,
                (now_iso,),
            ).fetchall()

        done = 0
        for row in due:
            quote = await self.live_book.get_quote(row["source"], row["market_id"], force_refresh=True)
            with self.db.connect() as conn:
                conn.execute(
                    """
                    UPDATE paper_tape_checks
                    SET checked_at = ?, status = ?, live_bid = ?, live_ask = ?,
                        live_midpoint = ?, live_spread = ?, live_bid_size_usd = ?,
                        live_ask_size_usd = ?, error = ?
                    WHERE id = ?
                    """,
                    (
                        quote.fetched_at,
                        "error" if quote.error else "done",
                        quote.best_bid,
                        quote.best_ask,
                        quote.midpoint,
                        quote.spread,
                        quote.bid_size_usd,
                        quote.ask_size_usd,
                        quote.error,
                        row["id"],
                    ),
                )
            done += 1
        return done

    # --- 3. Nightly Bulk Resolved Sync ---
    async def sync_resolved_bulk_if_enabled(self, cfg: FilterConfig | None = None) -> int:
        if not self.is_enabled(cfg):
            return 0
        now_iso = utc_now_iso()
        batch: list[tuple[Any, ...]] = []
        count = 0
        async for rec in self.pdata.stream_resolved_bulk(sources=set(CORE_VENUES)):
            batch.append(
                (
                    str(rec.get("source", "")),
                    str(rec.get("market_id") or rec.get("id") or ""),
                    rec.get("event_id"),
                    rec.get("result"),
                    rec.get("last_price") if rec.get("last_price") is not None else rec.get("probability"),
                    rec.get("closed_time"),
                    now_iso,
                )
            )
            if len(batch) >= 2000:
                self._upsert_resolved_batch(batch)
                count += len(batch)
                batch.clear()
        if batch:
            self._upsert_resolved_batch(batch)
            count += len(batch)
        return count

    def _upsert_resolved_batch(self, batch: list[tuple[Any, ...]]) -> None:
        with self.db.connect() as conn:
            conn.executemany(
                """
                INSERT OR REPLACE INTO resolved_outcomes (
                    source, market_id, event_id, result, last_price, closed_time, synced_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                batch,
            )

    # --- 4. Daily ZSTD Parquet Export + Google Drive Upload + 14d Local Prune ---
    async def run_daily_archive_job(self, target_date: str | None = None, cfg: FilterConfig | None = None) -> dict[str, Any]:
        if not self.is_enabled(cfg):
            return {"status": "skipped", "reason": "ARCHIVE_ENABLED is false"}

        import pyarrow as pa
        import pyarrow.parquet as pq

        run_date = target_date or (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
        started_at = utc_now_iso()
        self.parquet_dir.mkdir(parents=True, exist_ok=True)

        exported_files: list[tuple[Path, list[str]]] = []
        snaps_n = signals_n = resolved_n = uploaded_n = verified_n = pruned_n = 0

        try:
            await self.sync_resolved_bulk_if_enabled(cfg)

            with self.db.connect() as conn:
                snap_rows = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM market_snapshots WHERE snapshot_ts LIKE ?",
                        (f"{run_date}%",),
                    ).fetchall()
                ]
                sig_rows = [
                    dict(r)
                    for r in conn.execute(
                        """
                        SELECT s.*, p.horizon_label, p.due_at, p.checked_at AS pt_checked_at,
                               p.live_bid AS pt_bid, p.live_ask AS pt_ask, p.live_midpoint AS pt_mid,
                               p.live_spread AS pt_spread
                        FROM signals_log s
                        LEFT JOIN paper_tape_checks p ON p.signal_id = s.id
                        WHERE s.created_at LIKE ?
                        """,
                        (f"{run_date}%",),
                    ).fetchall()
                ]
                res_rows = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM resolved_outcomes WHERE synced_at LIKE ?",
                        (f"{run_date}%",),
                    ).fetchall()
                ]

            day_dir = self.parquet_dir / f"dt={run_date}"
            day_dir.mkdir(parents=True, exist_ok=True)

            for rows, subdir, fname in (
                (snap_rows, "snapshots", "market_snapshots.parquet"),
                (sig_rows, "signals", "signals_and_paper_tape.parquet"),
                (res_rows, "resolved", "resolved_outcomes.parquet"),
            ):
                if not rows:
                    continue
                out_path = day_dir / fname
                table = pa.Table.from_pylist(rows)
                pq.write_table(table, out_path, compression="zstd")
                exported_files.append((out_path, [subdir, f"dt={run_date}"]))

            snaps_n, signals_n, resolved_n = len(snap_rows), len(sig_rows), len(res_rows)

            if self.is_gdrive_enabled(cfg):
                for fpath, subfolder in exported_files:
                    res = self.gdrive.upload_and_verify(fpath, subfolder)
                    uploaded_n += 1
                    if res.get("verified"):
                        verified_n += 1
                        fpath.unlink(missing_ok=True)
                if day_dir.exists() and not any(day_dir.iterdir()):
                    day_dir.rmdir()

            # Prune local SQLite snapshots older than LOCAL_RETENTION_DAYS
            cutoff_iso = (
                datetime.now(timezone.utc) - timedelta(days=settings.local_retention_days)
            ).isoformat()
            with self.db.connect() as conn:
                cur = conn.execute("DELETE FROM market_snapshots WHERE snapshot_ts < ?", (cutoff_iso,))
                pruned_n = cur.rowcount
                conn.execute("PRAGMA incremental_vacuum;")
                conn.execute(
                    """
                    INSERT INTO archive_runs (
                        run_date, started_at, finished_at, status, snapshots_exported,
                        signals_exported, resolved_exported, gdrive_uploaded, verified_md5,
                        local_pruned, error
                    ) VALUES (?, ?, ?, 'ok', ?, ?, ?, ?, ?, ?, NULL)
                    """,
                    (
                        run_date,
                        started_at,
                        utc_now_iso(),
                        snaps_n,
                        signals_n,
                        resolved_n,
                        uploaded_n,
                        verified_n,
                        pruned_n,
                    ),
                )

            return {
                "status": "ok",
                "run_date": run_date,
                "snapshots_exported": snaps_n,
                "signals_exported": signals_n,
                "resolved_exported": resolved_n,
                "gdrive_uploaded": uploaded_n,
                "verified_md5": verified_n,
                "local_pruned": pruned_n,
            }
        except Exception as exc:
            logger.exception("Daily archive run failed for %s", run_date)
            with self.db.connect() as conn:
                conn.execute(
                    """
                    INSERT INTO archive_runs (
                        run_date, started_at, finished_at, status, error
                    ) VALUES (?, ?, ?, 'error', ?)
                    """,
                    (run_date, started_at, utc_now_iso(), str(exc)),
                )
            return {"status": "error", "error": str(exc)}
