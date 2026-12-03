from __future__ import annotations

from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime environment configuration loaded from .env and process env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_host: str = "0.0.0.0"
    app_port: int = 8000
    dashboard_username: str = "admin"
    dashboard_password: str = ""

    pdata_base_url: str = "https://api.pdata.world"
    pdata_user_agent: str = "pdatascanner/0.1 (+https://github.com/iamnshrd/pdatascanner)"
    poll_interval_minutes: int = 4
    poll_on_startup: bool = True

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    telegram_enabled: bool = True

    db_path: str = "data/pdatascanner.db"
    parquet_dir: str = "data/parquet"
    local_retention_days: int = 14

    # Historical data collection is architected & ready, but OFF by default.
    archive_enabled: bool = False
    gdrive_upload_enabled: bool = False
    gdrive_credentials_file: str = "data/credentials.json"
    gdrive_token_file: str = "data/token.json"
    gdrive_folder_id: str = ""
    archive_export_hour_utc: int = 3
    archive_export_minute_utc: int = 15

    # Path to compiled frontend static bundle (populated in Docker / build)
    static_dir: str = ""

    @property
    def telegram_active(self) -> bool:
        return bool(self.telegram_enabled and self.telegram_bot_token.strip() and self.telegram_chat_id.strip())

    @property
    def auth_enabled(self) -> bool:
        return bool(self.dashboard_password.strip())

    @property
    def resolved_static_dir(self) -> Path | None:
        candidates = []
        if self.static_dir:
            candidates.append(Path(self.static_dir))
        repo_root = Path(__file__).resolve().parents[2]
        candidates.append(repo_root / "frontend" / "dist")
        candidates.append(Path("/app/static"))
        for path in candidates:
            if path.is_dir() and (path / "index.html").is_file():
                return path
        return None


settings = Settings()
