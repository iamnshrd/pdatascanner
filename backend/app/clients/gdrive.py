from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Any

from app.config import settings

logger = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/drive.file"]


def compute_file_md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class GDriveUploader:
    """
    OAuth 2.0 Google Drive uploader for daily Parquet archives.

    Architected and ready to use once ARCHIVE_ENABLED=true & GDRIVE_UPLOAD_ENABLED=true,
    after completing one-time OAuth consent via `scripts/auth_gdrive.py`.
    """

    def __init__(
        self,
        token_file: str | Path | None = None,
        folder_id: str | None = None,
    ) -> None:
        self.token_file = Path(token_file or settings.gdrive_token_file)
        self.folder_id = (folder_id if folder_id is not None else settings.gdrive_folder_id).strip()

    def readiness(self) -> dict[str, Any]:
        return {
            "credentials_present": Path(settings.gdrive_credentials_file).is_file(),
            "token_present": self.token_file.is_file(),
            "folder_id_set": bool(self.folder_id),
            "ready": self.token_file.is_file() and bool(self.folder_id),
        }

    def _build_service(self) -> Any:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build

        if not self.token_file.is_file():
            raise FileNotFoundError(
                f"Google Drive OAuth token not found at {self.token_file}. "
                "Run `python scripts/auth_gdrive.py` first."
            )
        creds = Credentials.from_authorized_user_file(str(self.token_file), SCOPES)
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            self.token_file.write_text(creds.to_json(), encoding="utf-8")
        return build("drive", "v3", credentials=creds, cache_discovery=False)

    def _ensure_subfolder(self, service: Any, parent_id: str, name: str) -> str:
        safe_name = name.replace("'", "\\'")
        q = (
            f"name = '{safe_name}' and '{parent_id}' in parents "
            "and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
        )
        res = service.files().list(q=q, fields="files(id, name)", pageSize=1).execute()
        files = res.get("files") or []
        if files:
            return str(files[0]["id"])
        created = (
            service.files()
            .create(
                body={
                    "name": name,
                    "mimeType": "application/vnd.google-apps.folder",
                    "parents": [parent_id],
                },
                fields="id",
            )
            .execute()
        )
        return str(created["id"])

    def upload_and_verify(self, local_path: Path, subfolder_parts: list[str]) -> dict[str, Any]:
        """Upload a Parquet file and verify remote md5Checksum + file size before approving local cleanup."""
        from googleapiclient.http import MediaFileUpload

        if not self.folder_id:
            raise ValueError("GDRIVE_FOLDER_ID is not configured")

        local_md5 = compute_file_md5(local_path)
        local_size = local_path.stat().st_size

        service = self._build_service()
        parent_id = self.folder_id
        for part in subfolder_parts:
            parent_id = self._ensure_subfolder(service, parent_id, part)

        media = MediaFileUpload(str(local_path), mimetype="application/octet-stream", resumable=True)
        uploaded = (
            service.files()
            .create(
                body={"name": local_path.name, "parents": [parent_id]},
                media_body=media,
                fields="id, name, size, md5Checksum",
            )
            .execute()
        )

        remote_md5 = uploaded.get("md5Checksum")
        remote_size = int(uploaded.get("size") or 0)
        verified = (remote_md5 == local_md5) and (remote_size == local_size)
        if not verified:
            raise RuntimeError(
                f"Google Drive upload verification failed for {local_path.name}: "
                f"local=({local_size}, {local_md5}) vs remote=({remote_size}, {remote_md5})"
            )

        logger.info("Verified Google Drive upload for %s (id=%s, md5=%s)", local_path.name, uploaded["id"], remote_md5)
        return {
            "file_id": uploaded["id"],
            "name": uploaded["name"],
            "size": remote_size,
            "md5": remote_md5,
            "verified": True,
        }
