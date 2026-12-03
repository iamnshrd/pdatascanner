from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.clients.gdrive import GDriveUploader
from app.clients.live_book import LiveBookVerifier
from app.clients.pdata import PDataClient
from app.db import Database
from app.models import FilterConfig, LiveBookQuote, get_preset_config
from app.services.archival import ArchivalPipeline
from app.services.detectors import (
    build_awakening,
    build_clean_tape,
    build_discrepancy_pairs,
    build_fresh_listings,
    compute_annualized_irr_pct,
    detect_date_monotonicity_violations,
)

NOW = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone.utc)


def _sample_markets() -> tuple[list[dict], dict]:
    events = {
        ("polymarket", "ev1"): {
            "source": "polymarket",
            "event_id": "ev1",
            "title": "Fed Decision in December?",
            "categories": ["Politics", "Economy"],
            "countries": ["United States"],
            "volume_total": 1200000.0,
            "open_interest": 450000.0,
            "pdata_url": "https://pdata.world/events/polymarket/ev1",
            "venue_url": "https://polymarket.com/event/fed",
        },
        ("kalshi", "ev_deadline"): {
            "source": "kalshi",
            "event_id": "ev_deadline",
            "title": "Will Company X IPO?",
            "categories": ["Business", "Tech"],
            "countries": ["United States"],
            "volume_total": 300000.0,
            "open_interest": 80000.0,
            "pdata_url": "https://pdata.world/events/kalshi/ev_deadline",
        },
    }
    markets = [
        # 1. Mature Polymarket firm market with strong volume acceleration (liquidity populated, bid/ask size null)
        {
            "source": "polymarket",
            "market_id": "m_poly_awake",
            "event_id": "ev1",
            "event_title": "Fed Decision in December?",
            "question": "Will Fed hold rates?",
            "outcome_label": "No change",
            "categories": ["Politics", "Economy"],
            "countries": ["United States"],
            "probability": 0.42,
            "prob_24h_change": 0.08,
            "best_bid": 0.41,
            "best_ask": 0.43,
            "spread": 0.02,
            "best_bid_size": None,
            "best_ask_size": None,
            "liquidity": 25000.0,
            "quote_tier": "firm",
            "price_basis": "midpoint",
            "volume_24hr": 180000.0,
            "volume_24h_change": 120000.0,  # prior=60k -> 3.0x accel
            "volume_total": 500000.0,  # 36% lifetime vol in 24h
            "normalized_vol_24hr": 92.0,
            "normalized_volume": 74.0,  # +18 rank jump
            "added_at": (NOW - timedelta(days=20)).isoformat(),
            "end_date": (NOW + timedelta(days=15)).isoformat(),
            "tracked_under_24h": False,
            "checked_at": None,
            "fetched_at": (NOW - timedelta(minutes=12)).isoformat(),
            "updated_at": (NOW - timedelta(minutes=12)).isoformat(),
            "chart_24h": [0.34, 0.36, 0.40, 0.42],
        },
        # 2. Brand-new market (<12h) — MUST appear in Fresh Listings, MUST NOT trigger Awakening!
        {
            "source": "kalshi",
            "market_id": "m_kalshi_fresh",
            "event_id": "ev_fresh",
            "event_title": "New Antitrust Ruling?",
            "question": "Will court block merger?",
            "outcome_label": "Yes",
            "categories": ["Business", "Politics"],
            "countries": ["United States"],
            "probability": 0.55,
            "prob_24h_change": 0.10,
            "best_bid": 0.52,
            "best_ask": 0.58,
            "spread": 0.06,
            "best_bid_size": 800.0,
            "best_ask_size": 900.0,
            "liquidity": None,
            "quote_tier": "indicative",
            "price_basis": "midpoint",
            "volume_24hr": 6500.0,
            "volume_24h_change": 6500.0,
            "volume_total": 6500.0,
            "added_at": (NOW - timedelta(hours=8)).isoformat(),
            "end_date": (NOW + timedelta(days=30)).isoformat(),
            "tracked_under_24h": True,
            "checked_at": (NOW - timedelta(minutes=7)).isoformat(),
            "chart_24h": [0.45, 0.55],
        },
        # 3. Excluded Sports category — MUST be dropped everywhere
        {
            "source": "kalshi",
            "market_id": "m_sports",
            "event_id": "ev_sports",
            "event_title": "NBA Game",
            "question": "Team A wins?",
            "categories": ["Sports"],
            "probability": 0.50,
            "spread": 0.01,
            "best_bid_size": 50000.0,
            "best_ask_size": 50000.0,
            "quote_tier": "firm",
            "volume_24hr": 9000000.0,
            "volume_total": 9000000.0,
            "added_at": (NOW - timedelta(days=5)).isoformat(),
            "end_date": (NOW + timedelta(days=5)).isoformat(),
            "tracked_under_24h": False,
        },
        # 4 & 5. Monotonicity violation pair: P(Before March 2027) = 0.45 > P(Before December 2027) = 0.36
        {
            "source": "kalshi",
            "market_id": "m_ipo_mar",
            "event_id": "ev_deadline",
            "event_title": "Will Company X IPO?",
            "question": "Will Company X IPO before March 2027?",
            "outcome_label": "Before March 2027",
            "categories": ["Business", "Tech"],
            "probability": 0.45,
            "spread": 0.02,
            "best_bid_size": 1000.0,
            "best_ask_size": 1000.0,
            "quote_tier": "firm",
            "volume_24hr": 40000.0,
            "volume_total": 120000.0,
            "added_at": (NOW - timedelta(days=10)).isoformat(),
            "end_date": (NOW + timedelta(days=100)).isoformat(),
            "tracked_under_24h": False,
        },
        {
            "source": "kalshi",
            "market_id": "m_ipo_dec",
            "event_id": "ev_deadline",
            "event_title": "Will Company X IPO?",
            "question": "Will Company X IPO before December 2027?",
            "outcome_label": "Before December 2027",
            "categories": ["Business", "Tech"],
            "probability": 0.36,
            "spread": 0.02,
            "best_bid_size": 1200.0,
            "best_ask_size": 1200.0,
            "quote_tier": "firm",
            "volume_24hr": 45000.0,
            "volume_total": 180000.0,
            "added_at": (NOW - timedelta(days=10)).isoformat(),
            "end_date": (NOW + timedelta(days=360)).isoformat(),
            "tracked_under_24h": False,
        },
    ]
    return markets, events


def test_clean_tape_venue_aware_depth_and_category_filter():
    markets, events = _sample_markets()
    cfg = get_preset_config("balanced")
    groups = build_clean_tape(markets, events, cfg, set(), {}, now=NOW)
    event_ids = {g.event_id for g in groups}
    assert "ev1" in event_ids  # Polymarket passes using liquidity even with null bid/ask sizes
    assert "ev_deadline" in event_ids  # Kalshi passes using best_bid_size/best_ask_size
    assert "ev_sports" not in event_ids  # Excluded category
    assert "ev_fresh" not in event_ids  # Too thin/indicative/low volume for Clean Tape

    ev1 = next(g for g in groups if g.event_id == "ev1")
    assert ev1.lead_market.snapshot_age_min == 12.0  # Fallback to fetched_at when checked_at is None


def test_awakening_excludes_fresh_markets_and_tags_reasons():
    markets, events = _sample_markets()
    cfg = get_preset_config("balanced")
    hits = build_awakening(markets, events, cfg, set(), {}, now=NOW)
    ids = [h.market_id for h in hits]
    assert "m_poly_awake" in ids
    assert "m_kalshi_fresh" not in ids
    hit = hits[0]
    assert any("Vol Accel" in r for r in hit.trigger_reasons)
    assert any("Repricing" in r for r in hit.trigger_reasons)


def test_fresh_listings_captures_new_indicative_markets():
    markets, events = _sample_markets()
    cfg = get_preset_config("balanced")
    fresh = build_fresh_listings(markets, events, cfg, set(), {}, now=NOW)
    assert [m.market_id for m in fresh] == ["m_kalshi_fresh"]


def test_discrepancy_pairs_flags_end_date_mismatch_and_computes_live_irr():
    markets, events = _sample_markets()
    cfg = get_preset_config("balanced")
    raw_pairs = [
        {
            "question": "Who leaves Cabinet next?",
            "outcome": "Candidate A",
            "left": {
                "source": "polymarket",
                "event_id": "ev1",
                "market_id": "m_poly_awake",
                "title": "Who leaves Cabinet next?",
                "probability": 0.20,
                "best_bid": 0.19,
                "best_ask": 0.21,
                "volume_24hr": 50000.0,
                "volume": 200000.0,
                "end_date": (NOW + timedelta(days=90)).isoformat(),
                "url": "https://pdata.world/events/polymarket/ev1",
            },
            "right": {
                "source": "kalshi",
                "event_id": "ev_k",
                "market_id": "k1",
                "title": "Who leaves Cabinet next?",
                "probability": 0.28,
                "best_bid": 0.27,
                "best_ask": 0.29,
                "volume_24hr": 30000.0,
                "volume": 100000.0,
                "end_date": (NOW + timedelta(days=110)).isoformat(),
                "url": "https://pdata.world/events/kalshi/ev_k",
            },
            "gap": 0.08,
            "similarity": 0.97,
        }
    ]
    live_quotes = {
        ("polymarket", "m_poly_awake"): LiveBookQuote(
            source="polymarket",
            market_id="m_poly_awake",
            best_bid=0.20,
            best_ask=0.21,
            midpoint=0.205,
            spread=0.01,
            fetched_at=NOW.isoformat(),
        ),
        ("kalshi", "k1"): LiveBookQuote(
            source="kalshi",
            market_id="k1",
            best_bid=0.27,
            best_ask=0.28,
            midpoint=0.275,
            spread=0.01,
            fetched_at=NOW.isoformat(),
        ),
    }
    res = build_discrepancy_pairs(raw_pairs, markets, events, cfg, set(), live_quotes=live_quotes, now=NOW)
    assert len(res) == 1
    pair = res[0]
    assert pair.end_date_warning is True
    assert pair.end_date_diff_days == 20.0
    assert pair.live_gap == pytest.approx(0.07, abs=1e-4)
    assert pair.live_executable_edge == pytest.approx(0.06, abs=1e-4)  # 0.27 bid - 0.21 ask
    assert pair.live_irr_pct == compute_annualized_irr_pct(0.06, (NOW + timedelta(days=110)).isoformat(), NOW)


def test_monotonicity_violation_detector():
    markets, events = _sample_markets()
    # Add regression case: valid cumulative ladder ("December 6, 2026" 0.05 < "December 31, 2026" 0.70 < "March 31, 2027" 0.74)
    # MUST NOT produce any false-positive violations!
    events[("polymarket", "ev_valid_ladder")] = {
        "source": "polymarket",
        "event_id": "ev_valid_ladder",
        "title": "Leader out by...?",
        "categories": ["Politics"],
    }
    for mid, label, prob, end_days in (
        ("m_d1", "December 6, 2026", 0.05, 3),
        ("m_d2", "December 31, 2026", 0.70, 28),
        ("m_d3", "March 31, 2027", 0.74, 118),
    ):
        markets.append(
            {
                "source": "polymarket",
                "market_id": mid,
                "event_id": "ev_valid_ladder",
                "event_title": "Leader out by...?",
                "question": f"Leader out by {label}?",
                "outcome_label": label,
                "categories": ["Politics"],
                "probability": prob,
                "spread": 0.01,
                "liquidity": 50000.0,
                "quote_tier": "firm",
                "volume_24hr": 60000.0,
                "volume_total": 100000.0,
                "added_at": (NOW - timedelta(days=10)).isoformat(),
                "end_date": (NOW + timedelta(days=end_days)).isoformat(),
                "tracked_under_24h": False,
            }
        )

    # Regression 2: survival ladder ("continues through") is reverse-monotonic and MUST NOT fire
    events[("polymarket", "ev_survival")] = {
        "source": "polymarket",
        "event_id": "ev_survival",
        "title": "Ceasefire continues through...?",
        "categories": ["World"],
    }
    for mid, label, prob, end_iso in (
        ("m_s1", "December 15, 2026", 0.80, "2026-12-16T04:59:00Z"),
        ("m_s2", "January 31, 2027", 0.20, "2027-02-01T04:59:00Z"),
    ):
        markets.append(
            {
                "source": "polymarket",
                "market_id": mid,
                "event_id": "ev_survival",
                "event_title": "Ceasefire continues through...?",
                "question": f"Ceasefire continues through {label}?",
                "outcome_label": label,
                "categories": ["World"],
                "probability": prob,
                "spread": 0.01,
                "liquidity": 50000.0,
                "quote_tier": "firm",
                "volume_24hr": 60000.0,
                "volume_total": 100000.0,
                "added_at": (NOW - timedelta(days=10)).isoformat(),
                "end_date": end_iso,
                "tracked_under_24h": False,
            }
        )

    # Regression 3: "December 31" without explicit year ending 2027-01-01T04:59:00Z (UTC midnight rollover)
    # is Dec 31, 2026 (0.12) < March 31, 2027 (0.30) — valid, MUST NOT fire!
    events[("polymarket", "ev_rollover")] = {
        "source": "polymarket",
        "event_id": "ev_rollover",
        "title": "Official out by...?",
        "categories": ["Politics"],
    }
    for mid, label, prob, end_iso in (
        ("m_r1", "December 31", 0.12, "2027-01-01T04:59:00Z"),
        ("m_r2", "March 31, 2027", 0.30, "2027-04-01T04:59:00Z"),
    ):
        markets.append(
            {
                "source": "polymarket",
                "market_id": mid,
                "event_id": "ev_rollover",
                "event_title": "Official out by...?",
                "question": f"Official out by {label}?",
                "outcome_label": label,
                "categories": ["Politics"],
                "probability": prob,
                "spread": 0.01,
                "liquidity": 50000.0,
                "quote_tier": "firm",
                "volume_24hr": 60000.0,
                "volume_total": 100000.0,
                "added_at": (NOW - timedelta(days=10)).isoformat(),
                "end_date": end_iso,
                "tracked_under_24h": False,
            }
        )

    cfg = get_preset_config("balanced")
    violations = detect_date_monotonicity_violations(markets, events, cfg, set(), {}, now=NOW)
    assert len(violations) == 1
    assert violations[0].event_id == "ev_deadline"
    assert violations[0].earlier_deadline == "2027-03-31"
    assert violations[0].later_deadline == "2027-12-31"
    assert violations[0].violation_pp == pytest.approx(9.0, abs=0.01)


@pytest.mark.asyncio
async def test_archival_pipeline_is_noop_when_disabled_and_records_when_enabled(tmp_path: Path):
    db = Database(db_path=tmp_path / "test.db")
    archival = ArchivalPipeline(
        db=db,
        pdata=PDataClient(),
        live_book=LiveBookVerifier(db=db),
        gdrive=GDriveUploader(token_file=tmp_path / "missing_token.json", folder_id=""),
        parquet_dir=tmp_path / "parquet",
    )
    markets, events = _sample_markets()

    # Default config: ARCHIVE_ENABLED=false -> strict NO-OP
    cfg_off = FilterConfig(archive_enabled=False)
    assert archival.record_snapshots_if_enabled(markets, events, cfg_off) == 0
    assert db.get_archive_table_counts()["market_snapshots"] == 0
    res_skip = await archival.run_daily_archive_job(cfg=cfg_off)
    assert res_skip["status"] == "skipped"

    # When explicitly enabled: deduplicated snapshot recording works
    cfg_on = FilterConfig(archive_enabled=True, gdrive_upload_enabled=False)
    inserted_first = archival.record_snapshots_if_enabled(markets, events, cfg_on)
    inserted_second = archival.record_snapshots_if_enabled(markets, events, cfg_on)
    assert inserted_first == len(markets)
    assert inserted_second == 0  # Deduplicated!
