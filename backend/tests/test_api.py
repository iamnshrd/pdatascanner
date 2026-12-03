from __future__ import annotations

import base64
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def test_api_routes_and_presets_and_mute_flow(tmp_path: Path):
    cfg = Settings(
        db_path=str(tmp_path / "api_test.db"),
        parquet_dir=str(tmp_path / "parquet"),
        archive_enabled=False,
        poll_on_startup=False,
        dashboard_password="",
    )
    app = create_app(custom_settings=cfg, enable_scheduler=False)
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200

        st = client.get("/api/status").json()
        assert st["archive"]["archive_enabled"] is False
        assert st["archive"]["table_counts"]["market_snapshots"] == 0
        assert len(st["default_categories"]) == 10

        # Apply strict preset
        strict = client.post("/api/settings/preset/strict").json()
        assert strict["preset_name"] == "strict"
        assert strict["min_volume_24hr"] == 50000.0
        assert strict["archive_enabled"] is False

        # Mute & unmute event
        assert client.post("/api/muted", json={"source": "kalshi", "event_id": "EV1", "title": "Noise"}).status_code == 200
        muted = client.get("/api/muted").json()
        assert muted["total"] == 1
        assert client.delete("/api/muted/kalshi/EV1").json()["unmuted"] is True
        assert client.get("/api/muted").json()["total"] == 0

        # All radar views respond cleanly on empty DB
        assert client.get("/api/radar/clean-tape").status_code == 200
        assert client.get("/api/radar/awakening").status_code == 200
        assert client.get("/api/radar/fresh-listings").status_code == 200
        assert client.get("/api/radar/discrepancy").status_code == 200


def test_optional_basic_auth_protection(tmp_path: Path):
    cfg = Settings(
        db_path=str(tmp_path / "auth_test.db"),
        parquet_dir=str(tmp_path / "parquet"),
        dashboard_username="ops",
        dashboard_password="secret-pass",
        poll_on_startup=False,
    )
    app = create_app(custom_settings=cfg, enable_scheduler=False)
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200  # health stays open for Docker healthcheck
        assert client.get("/api/status").status_code == 401
        token = base64.b64encode(b"ops:secret-pass").decode()
        assert client.get("/api/status", headers={"Authorization": f"Basic {token}"}).status_code == 200
