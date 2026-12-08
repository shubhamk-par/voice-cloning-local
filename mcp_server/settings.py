from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from mcp_server.drive import resolve_path

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    database_url: str
    mcp_api_key: str
    public_base_url: str
    host: str
    port: int
    model_path: str
    poll_interval_sec: float
    max_base64_bytes: int
    gdrive_folder_name: str
    gdrive_folder_id: str | None
    google_drive_upload: bool
    google_oauth_client_secrets: str | None
    google_oauth_token_path: str | None
    google_service_account_json: str | None


def get_settings() -> Settings:
    database_url = os.getenv(
        "DATABASE_URL",
        "postgresql://postgres:postgres@172.168.18.224:5432/voice-cloning-local",
    )
    mcp_api_key = os.getenv("MCP_API_KEY", "").strip()
    if not mcp_api_key:
        raise RuntimeError("MCP_API_KEY is required. Set it in .env")

    oauth_secrets = resolve_path(os.getenv("GOOGLE_OAUTH_CLIENT_SECRETS") or None, ROOT)
    oauth_token = resolve_path(
        os.getenv("GOOGLE_OAUTH_TOKEN_PATH") or "google_drive_token.json",
        ROOT,
    )
    sa_json = resolve_path(os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON") or None, ROOT)

    return Settings(
        database_url=database_url,
        mcp_api_key=mcp_api_key,
        public_base_url=os.getenv("PUBLIC_BASE_URL", "http://127.0.0.1:8000").rstrip("/"),
        host=os.getenv("MCP_HOST", "0.0.0.0"),
        port=int(os.getenv("MCP_PORT", "8000")),
        model_path=os.getenv("MODEL_PATH", "Qwen/Qwen3-TTS-12Hz-0.6B-Base"),
        poll_interval_sec=float(os.getenv("POLL_INTERVAL_SEC", "2")),
        max_base64_bytes=int(os.getenv("MAX_BASE64_BYTES", str(15 * 1024 * 1024))),
        gdrive_folder_name=os.getenv("GDRIVE_FOLDER_NAME", "Voice Cloning Outputs"),
        gdrive_folder_id=os.getenv("GDRIVE_FOLDER_ID") or None,
        google_drive_upload=os.getenv("GOOGLE_DRIVE_UPLOAD", "0") == "1",
        google_oauth_client_secrets=str(oauth_secrets) if oauth_secrets else None,
        google_oauth_token_path=str(oauth_token) if oauth_token else None,
        google_service_account_json=str(sa_json) if sa_json else None,
    )
