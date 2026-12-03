from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from app.config import settings
from app.models import FilterConfig


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


SCHEMA_SQL = """
-- === Active operational tables (always active) ===
CREATE TABLE IF NOT EXISTS events_current (
    source TEXT NOT NULL,
    event_id TEXT NOT NULL,
    title TEXT NOT NULL,
    categories_json TEXT NOT NULL DEFAULT '[]',
    countries_json TEXT NOT NULL DEFAULT '[]',
    volume_24hr REAL NOT NULL DEFAULT 0.0,
    volume_24h_change REAL,
    volume_total REAL NOT NULL DEFAULT 0.0,
    open_interest REAL,
    liquidity REAL,
    end_date TEXT,
    pdata_url TEXT,
    venue_url TEXT,
    raw_json TEXT NOT NULL,
    synced_at TEXT NOT NULL,
    PRIMARY KEY (source, event_id)
);

CREATE TABLE IF NOT EXISTS markets_current (
    source TEXT NOT NULL,
    market_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    event_title TEXT NOT NULL DEFAULT '',
    question TEXT NOT NULL,
    outcome_label TEXT,
    categories_json TEXT NOT NULL DEFAULT '[]',
    countries_json TEXT NOT NULL DEFAULT '[]',
    probability REAL,
    prob_24h_change REAL,
    best_bid REAL,
    best_ask REAL,
    spread REAL,
    best_bid_size REAL,
    best_ask_size REAL,
    liquidity REAL,
    quote_tier TEXT,
    price_basis TEXT,
    volume_24hr REAL NOT NULL DEFAULT 0.0,
    volume_24h_change REAL,
    volume_total REAL NOT NULL DEFAULT 0.0,
    normalized_vol_24hr REAL,
    normalized_volume REAL,
    added_at TEXT,
    end_date TEXT,
    tracked_under_24h INTEGER NOT NULL DEFAULT 0,
    checked_at TEXT,
    updated_at TEXT,
    fetched_at TEXT,
    changed_at TEXT,
    chart_24h_json TEXT NOT NULL DEFAULT '[]',
    venue_url TEXT,
    pdata_url TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    closed INTEGER NOT NULL DEFAULT 0,
    synced_at TEXT NOT NULL,
    PRIMARY KEY (source, market_id)
);

CREATE INDEX IF NOT EXISTS idx_markets_current_source_vol
    ON markets_current (source, volume_24hr DESC);
CREATE INDEX IF NOT EXISTS idx_markets_current_event
    ON markets_current (source, event_id);
CREATE INDEX IF NOT EXISTS idx_markets_current_fresh
    ON markets_current (tracked_under_24h, added_at);

CREATE TABLE IF NOT EXISTS compare_pairs_current (
    pair_key TEXT PRIMARY KEY,
    left_source TEXT NOT NULL,
    left_market_id TEXT NOT NULL,
    right_source TEXT NOT NULL,
    right_market_id TEXT NOT NULL,
    gap REAL NOT NULL,
    raw_json TEXT NOT NULL,
    synced_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS venue_status_current (
    source TEXT PRIMARY KEY,
    checked_at TEXT,
    cycle_period_s REAL,
    coverage TEXT,
    in_totals INTEGER,
    late INTEGER,
    api_version TEXT,
    raw_json TEXT NOT NULL,
    synced_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS token_cache (
    market_id TEXT PRIMARY KEY,
    yes_token_id TEXT NOT NULL,
    no_token_id TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS muted_events (
    source TEXT NOT NULL,
    event_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    muted_at TEXT NOT NULL,
    PRIMARY KEY (source, event_id)
);

CREATE TABLE IF NOT EXISTS alert_cooldowns (
    alert_type TEXT NOT NULL,
    source TEXT NOT NULL,
    event_id TEXT NOT NULL,
    last_sent_at TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (alert_type, source, event_id)
);

CREATE TABLE IF NOT EXISTS poll_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    events_count INTEGER NOT NULL DEFAULT 0,
    markets_count INTEGER NOT NULL DEFAULT 0,
    pairs_count INTEGER NOT NULL DEFAULT 0,
    alerts_sent INTEGER NOT NULL DEFAULT 0,
    error TEXT
);

-- === Archival tables (created by migration, ONLY populated when ARCHIVE_ENABLED=true) ===
CREATE TABLE IF NOT EXISTS market_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_ts TEXT NOT NULL,
    source TEXT NOT NULL,
    market_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    probability REAL,
    best_bid REAL,
    best_ask REAL,
    spread REAL,
    best_bid_size REAL,
    best_ask_size REAL,
    liquidity REAL,
    quote_tier TEXT,
    price_basis TEXT,
    volume_24hr REAL,
    volume_24h_change REAL,
    volume_total REAL,
    prob_24h_change REAL,
    open_interest REAL,
    changed_at TEXT,
    dedup_hash TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_snapshots_ts ON market_snapshots (snapshot_ts);
CREATE INDEX IF NOT EXISTS idx_snapshots_market_ts ON market_snapshots (source, market_id, snapshot_ts DESC);

CREATE TABLE IF NOT EXISTS signals_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    signal_type TEXT NOT NULL,
    source TEXT NOT NULL,
    event_id TEXT NOT NULL,
    market_id TEXT NOT NULL,
    event_title TEXT NOT NULL,
    question TEXT NOT NULL,
    trigger_reasons_json TEXT NOT NULL DEFAULT '[]',
    pdata_prob REAL,
    pdata_vol_24hr REAL,
    live_bid REAL,
    live_ask REAL,
    live_spread REAL,
    live_bid_size_usd REAL,
    live_ask_size_usd REAL,
    payload_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS paper_tape_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    signal_id INTEGER NOT NULL,
    horizon_label TEXT NOT NULL,
    due_at TEXT NOT NULL,
    checked_at TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    live_bid REAL,
    live_ask REAL,
    live_midpoint REAL,
    live_spread REAL,
    live_bid_size_usd REAL,
    live_ask_size_usd REAL,
    error TEXT,
    FOREIGN KEY (signal_id) REFERENCES signals_log(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_paper_tape_due ON paper_tape_checks (status, due_at);

CREATE TABLE IF NOT EXISTS resolved_outcomes (
    source TEXT NOT NULL,
    market_id TEXT NOT NULL,
    event_id TEXT,
    result TEXT,
    last_price REAL,
    closed_time TEXT,
    synced_at TEXT NOT NULL,
    PRIMARY KEY (source, market_id)
);

CREATE TABLE IF NOT EXISTS archive_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_date TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    snapshots_exported INTEGER NOT NULL DEFAULT 0,
    signals_exported INTEGER NOT NULL DEFAULT 0,
    resolved_exported INTEGER NOT NULL DEFAULT 0,
    gdrive_uploaded INTEGER NOT NULL DEFAULT 0,
    verified_md5 INTEGER NOT NULL DEFAULT 0,
    local_pruned INTEGER NOT NULL DEFAULT 0,
    error TEXT
);
"""


class Database:
    """Thread-safe SQLite WAL repository for operational state and architected archive tables."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path or settings.db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path), timeout=30.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            conn.execute("PRAGMA busy_timeout=10000;")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.execute("PRAGMA auto_vacuum=INCREMENTAL;")
            conn.executescript(SCHEMA_SQL)

    # --- Settings ---
    def get_filter_config(self) -> FilterConfig:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT value_json FROM app_settings WHERE key = 'filter_config'"
            ).fetchone()
        if not row:
            cfg = FilterConfig(
                archive_enabled=settings.archive_enabled,
                gdrive_upload_enabled=settings.gdrive_upload_enabled,
            )
            self.save_filter_config(cfg)
            return cfg
        data = json.loads(row["value_json"])
        return FilterConfig.model_validate(data)

    def save_filter_config(self, cfg: FilterConfig) -> FilterConfig:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO app_settings (key, value_json, updated_at)
                VALUES ('filter_config', ?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at
                """,
                (cfg.model_dump_json(), now),
            )
        return cfg

    # --- Muted events ---
    def list_muted_events(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT source, event_id, title, reason, muted_at FROM muted_events ORDER BY muted_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def get_muted_keys(self) -> set[tuple[str, str]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT source, event_id FROM muted_events").fetchall()
        return {(r["source"], r["event_id"]) for r in rows}

    def mute_event(self, source: str, event_id: str, title: str = "", reason: str = "") -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO muted_events (source, event_id, title, reason, muted_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(source, event_id) DO UPDATE SET
                    title = CASE WHEN excluded.title != '' THEN excluded.title ELSE muted_events.title END,
                    reason = excluded.reason,
                    muted_at = excluded.muted_at
                """,
                (source, event_id, title, reason, utc_now_iso()),
            )

    def unmute_event(self, source: str, event_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM muted_events WHERE source = ? AND event_id = ?",
                (source, event_id),
            )
        return cur.rowcount > 0

    # --- Current snapshots upsert ---
    def replace_current_state(
        self,
        events: list[dict[str, Any]],
        markets: list[dict[str, Any]],
        pairs: list[dict[str, Any]],
        venue_status: dict[str, dict[str, Any]],
        api_version: str | None = None,
    ) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            if events:
                conn.execute("DELETE FROM events_current")
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO events_current (
                        source, event_id, title, categories_json, countries_json,
                        volume_24hr, volume_24h_change, volume_total, open_interest,
                        liquidity, end_date, pdata_url, venue_url, raw_json, synced_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            str(e.get("source", "")),
                            str(e.get("id", "")),
                            str(e.get("title", "")),
                            json.dumps(e.get("categories") or []),
                            json.dumps(e.get("countries") or []),
                            float(e.get("volume_24hr") or 0.0),
                            e.get("volume_24h_change"),
                            float(e.get("volume") or 0.0),
                            e.get("open_interest"),
                            e.get("liquidity"),
                            e.get("end_date"),
                            e.get("pdata_url"),
                            e.get("url"),
                            json.dumps(e),
                            now,
                        )
                        for e in events
                        if e.get("source") and e.get("id")
                    ],
                )

            if markets:
                conn.execute("DELETE FROM markets_current")
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO markets_current (
                        source, market_id, event_id, event_title, question, outcome_label,
                        categories_json, countries_json, probability, prob_24h_change,
                        best_bid, best_ask, spread, best_bid_size, best_ask_size, liquidity,
                        quote_tier, price_basis, volume_24hr, volume_24h_change, volume_total,
                        normalized_vol_24hr, normalized_volume, added_at, end_date,
                        tracked_under_24h, checked_at, updated_at, fetched_at, changed_at,
                        chart_24h_json, venue_url, pdata_url, active, closed, synced_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            str(m.get("source", "")),
                            str(m.get("id", "")),
                            str(m.get("event_id") or m.get("id", "")),
                            str(m.get("event_title") or m.get("question") or ""),
                            str(m.get("question") or m.get("event_title") or ""),
                            m.get("group_item_title"),
                            json.dumps(m.get("categories") or []),
                            json.dumps(m.get("countries") or []),
                            m.get("probability"),
                            m.get("prob_24h_change"),
                            m.get("best_bid"),
                            m.get("best_ask"),
                            m.get("spread"),
                            m.get("best_bid_size"),
                            m.get("best_ask_size"),
                            m.get("liquidity"),
                            m.get("quote_tier"),
                            m.get("price_basis"),
                            float(m.get("volume_24hr") or 0.0),
                            m.get("volume_24h_change"),
                            float(m.get("volume") or 0.0),
                            m.get("normalized_vol_24hr"),
                            m.get("normalized_volume"),
                            m.get("added_at"),
                            m.get("end_date"),
                            1 if m.get("tracked_under_24h") else 0,
                            m.get("checked_at"),
                            m.get("updated_at"),
                            m.get("fetched_at"),
                            m.get("changed_at"),
                            json.dumps(m.get("chart_24h") or []),
                            m.get("url"),
                            m.get("pdata_url"),
                            1 if m.get("active", True) else 0,
                            1 if m.get("closed", False) else 0,
                            now,
                        )
                        for m in markets
                        if m.get("source") and m.get("id")
                    ],
                )

            if pairs is not None:
                conn.execute("DELETE FROM compare_pairs_current")
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO compare_pairs_current (
                        pair_key, left_source, left_market_id, right_source, right_market_id,
                        gap, raw_json, synced_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            f"{p['left']['source']}:{p['left']['market_id']}|{p['right']['source']}:{p['right']['market_id']}",
                            str(p["left"]["source"]),
                            str(p["left"]["market_id"]),
                            str(p["right"]["source"]),
                            str(p["right"]["market_id"]),
                            float(p.get("gap") or 0.0),
                            json.dumps(p),
                            now,
                        )
                        for p in pairs
                        if p.get("left") and p.get("right")
                    ],
                )

            if venue_status:
                for src, info in venue_status.items():
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO venue_status_current (
                            source, checked_at, cycle_period_s, coverage, in_totals,
                            late, api_version, raw_json, synced_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            src,
                            info.get("checked_at"),
                            info.get("cycle_period_s"),
                            info.get("coverage"),
                            1 if info.get("in_totals") else 0,
                            1 if info.get("late") else 0,
                            api_version,
                            json.dumps(info),
                            now,
                        ),
                    )

    def load_current_events(self) -> dict[tuple[str, str], dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM events_current").fetchall()
        result: dict[tuple[str, str], dict[str, Any]] = {}
        for r in rows:
            d = dict(r)
            d["categories"] = json.loads(d.pop("categories_json") or "[]")
            d["countries"] = json.loads(d.pop("countries_json") or "[]")
            result[(d["source"], d["event_id"])] = d
        return result

    def load_current_markets(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM markets_current WHERE active = 1 AND closed = 0"
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["categories"] = json.loads(d.pop("categories_json") or "[]")
            d["countries"] = json.loads(d.pop("countries_json") or "[]")
            d["chart_24h"] = json.loads(d.pop("chart_24h_json") or "[]")
            d["tracked_under_24h"] = bool(d["tracked_under_24h"])
            d["active"] = bool(d["active"])
            d["closed"] = bool(d["closed"])
            out.append(d)
        return out

    def load_compare_pairs(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT raw_json FROM compare_pairs_current ORDER BY gap DESC"
            ).fetchall()
        return [json.loads(r["raw_json"]) for r in rows]

    def load_venue_status(self) -> dict[str, dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM venue_status_current").fetchall()
        return {r["source"]: dict(r) for r in rows}

    # --- Token cache for Polymarket Gamma -> CLOB ---
    def get_cached_token(self, market_id: str) -> str | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT yes_token_id FROM token_cache WHERE market_id = ?",
                (str(market_id),),
            ).fetchone()
        return str(row["yes_token_id"]) if row else None

    def set_cached_token(self, market_id: str, yes_token_id: str, no_token_id: str | None = None) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO token_cache (market_id, yes_token_id, no_token_id, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (str(market_id), str(yes_token_id), no_token_id, utc_now_iso()),
            )

    # --- Cooldowns & Poll Runs ---
    def is_on_cooldown(self, alert_type: str, source: str, event_id: str, cooldown_hours: float) -> bool:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT last_sent_at FROM alert_cooldowns
                WHERE alert_type = ? AND source = ? AND event_id = ?
                """,
                (alert_type, source, event_id),
            ).fetchone()
        if not row:
            return False
        last_sent = datetime.fromisoformat(row["last_sent_at"])
        if last_sent.tzinfo is None:
            last_sent = last_sent.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) - last_sent < timedelta(hours=cooldown_hours)

    def mark_alert_sent(self, alert_type: str, source: str, event_id: str, payload: dict[str, Any]) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO alert_cooldowns (alert_type, source, event_id, last_sent_at, payload_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (alert_type, source, event_id, utc_now_iso(), json.dumps(payload)),
            )

    def record_poll_run(
        self,
        started_at: str,
        status: str,
        events_count: int = 0,
        markets_count: int = 0,
        pairs_count: int = 0,
        alerts_sent: int = 0,
        error: str | None = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO poll_runs (
                    started_at, finished_at, status, events_count, markets_count,
                    pairs_count, alerts_sent, error
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (started_at, utc_now_iso(), status, events_count, markets_count, pairs_count, alerts_sent, error),
            )
            # Keep last 200 poll run entries to prevent unbounded growth
            conn.execute(
                """
                DELETE FROM poll_runs WHERE id NOT IN (
                    SELECT id FROM poll_runs ORDER BY id DESC LIMIT 200
                )
                """
            )

    def get_latest_poll_run(self) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM poll_runs ORDER BY id DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    def get_archive_table_counts(self) -> dict[str, int]:
        tables = [
            "market_snapshots",
            "signals_log",
            "paper_tape_checks",
            "resolved_outcomes",
            "archive_runs",
        ]
        counts: dict[str, int] = {}
        with self.connect() as conn:
            for t in tables:
                row = conn.execute(f"SELECT COUNT(*) AS c FROM {t}").fetchone()
                counts[t] = int(row["c"]) if row else 0
        return counts

    def get_db_size_bytes(self) -> int:
        if not self.db_path.exists():
            return 0
        total = self.db_path.stat().st_size
        for suffix in ("-wal", "-shm"):
            p = Path(f"{self.db_path}{suffix}")
            if p.exists():
                total += p.stat().st_size
        return total
