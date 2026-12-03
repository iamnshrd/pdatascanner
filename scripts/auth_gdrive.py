#!/usr/bin/env python3
"""
One-time OAuth 2.0 helper to generate `data/token.json` for personal Google Drive uploads.

Usage (when you are ready to enable ARCHIVE_ENABLED=true & GDRIVE_UPLOAD_ENABLED=true):
  1. In Google Cloud Console, enable "Google Drive API" and create an OAuth Client ID (Desktop app).
  2. Download the JSON file as `data/credentials.json`.
  3. Run: `python scripts/auth_gdrive.py`
  4. Approve access in your browser — `data/token.json` will be saved automatically.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/drive.file"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Authorize pdatascanner for Google Drive OAuth 2.0")
    parser.add_argument("--credentials", default="data/credentials.json", help="Path to OAuth client credentials.json")
    parser.add_argument("--token", default="data/token.json", help="Output path for token.json")
    args = parser.parse_args()

    cred_path = Path(args.credentials)
    token_path = Path(args.token)
    if not cred_path.is_file():
        raise SystemExit(
            f"Credentials file not found at {cred_path}. Download OAuth Desktop credentials from Google Cloud Console."
        )

    flow = InstalledAppFlow.from_client_secrets_file(str(cred_path), SCOPES)
    creds = flow.run_local_server(port=0)
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(creds.to_json(), encoding="utf-8")
    print(f"Saved OAuth token to {token_path}. Mount ./data into Docker and set GDRIVE_FOLDER_ID in .env.")


if __name__ == "__main__":
    main()
