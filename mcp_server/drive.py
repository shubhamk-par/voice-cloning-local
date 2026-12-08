"""Google Drive upload helpers (OAuth preferred, service account optional)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

DRIVE_SCOPES = ["https://www.googleapis.com/auth/drive.file"]


def resolve_path(path_value: str | None, root: Path) -> Path | None:
    if not path_value:
        return None
    path = Path(path_value)
    if not path.is_absolute():
        path = root / path
    return path.resolve()


# Backwards-compatible alias used by settings.py
resolve_service_account_json = resolve_path


def _import_drive_stack():
    try:
        from google.auth.transport.requests import Request
        from google.oauth2 import service_account
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
        from googleapiclient.errors import HttpError
        from googleapiclient.http import MediaInMemoryUpload
    except ImportError as exc:
        raise RuntimeError(
            "Missing Google libs. Install with:\n"
            "  pip install google-api-python-client google-auth google-auth-oauthlib"
        ) from exc
    return {
        "Request": Request,
        "service_account": service_account,
        "Credentials": Credentials,
        "InstalledAppFlow": InstalledAppFlow,
        "build": build,
        "HttpError": HttpError,
        "MediaInMemoryUpload": MediaInMemoryUpload,
    }


def authorize_oauth(
    *,
    client_secrets: str | Path,
    token_path: str | Path,
    open_browser: bool = True,
    port: int = 8090,
) -> Path:
    """
    Run interactive OAuth and save a refreshable token JSON.

    Prefer a Desktop OAuth client. If using a Web client, add these Authorized
    redirect URIs in Google Cloud Console:
      http://localhost:8090/
      http://127.0.0.1:8090/
    """
    libs = _import_drive_stack()
    secrets = Path(client_secrets)
    token = Path(token_path)
    if not secrets.exists():
        raise FileNotFoundError(f"OAuth client secrets not found: {secrets}")

    raw = secrets.read_text(encoding="utf-8")
    if '"web"' in raw and '"installed"' not in raw:
        print(
            "NOTE: This looks like a Web OAuth client.\n"
            f"In Google Cloud → Credentials → this client, add redirect URIs:\n"
            f"  http://localhost:{port}/\n"
            f"  http://127.0.0.1:{port}/\n"
            "Better: create a separate OAuth client of type Desktop app."
        )

    flow = libs["InstalledAppFlow"].from_client_secrets_file(str(secrets), DRIVE_SCOPES)
    creds = flow.run_local_server(
        port=port,
        open_browser=open_browser,
        redirect_uri_trailing_slash=True,
    )
    token.parent.mkdir(parents=True, exist_ok=True)
    token.write_text(creds.to_json(), encoding="utf-8")
    return token.resolve()


def _load_oauth_credentials(token_path: Path):
    libs = _import_drive_stack()
    if not token_path.exists():
        raise FileNotFoundError(
            f"OAuth token not found: {token_path}. "
            "Run: python authorize_google_drive.py"
        )
    creds = libs["Credentials"].from_authorized_user_file(str(token_path), DRIVE_SCOPES)
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(libs["Request"]())
        token_path.write_text(creds.to_json(), encoding="utf-8")
    if not creds or not creds.valid:
        raise RuntimeError(
            f"OAuth token invalid at {token_path}. Re-run: python authorize_google_drive.py"
        )
    return creds


def _load_service_account_credentials(service_account_json: Path):
    libs = _import_drive_stack()
    if not service_account_json.exists():
        raise FileNotFoundError(f"Service account JSON not found: {service_account_json}")
    return libs["service_account"].Credentials.from_service_account_file(
        str(service_account_json),
        scopes=["https://www.googleapis.com/auth/drive"],
    )


def build_drive_service(
    *,
    oauth_token_path: str | Path | None = None,
    service_account_json: str | Path | None = None,
):
    """Prefer OAuth user credentials; fall back to service account."""
    libs = _import_drive_stack()
    if oauth_token_path:
        creds = _load_oauth_credentials(Path(oauth_token_path))
        auth_mode = "oauth"
    elif service_account_json:
        creds = _load_service_account_credentials(Path(service_account_json))
        auth_mode = "service_account"
    else:
        raise RuntimeError(
            "No Drive credentials configured. Set GOOGLE_OAUTH_TOKEN_PATH "
            "(after authorize_google_drive.py) or GOOGLE_SERVICE_ACCOUNT_JSON."
        )
    service = libs["build"]("drive", "v3", credentials=creds, cache_discovery=False)
    return service, auth_mode


def upload_wav_to_drive(
    *,
    filename: str,
    audio: bytes,
    folder_id: str,
    oauth_token_path: str | Path | None = None,
    service_account_json: str | Path | None = None,
) -> tuple[str, str]:
    """
    Upload a WAV to Google Drive.

    OAuth uploads into the user's My Drive quota.
    Service accounts require a Shared drive folder.

    Returns (file_id, web_view_link).
    """
    libs = _import_drive_stack()
    service, auth_mode = build_drive_service(
        oauth_token_path=oauth_token_path,
        service_account_json=service_account_json,
    )
    media = libs["MediaInMemoryUpload"](audio, mimetype="audio/wav", resumable=False)

    try:
        created: dict[str, Any] = (
            service.files()
            .create(
                body={"name": filename, "parents": [folder_id]},
                media_body=media,
                fields="id, webViewLink",
                supportsAllDrives=True,
            )
            .execute()
        )
    except libs["HttpError"] as exc:
        body = str(exc)
        if auth_mode == "service_account" and (
            "storageQuotaExceeded" in body
            or "Service Accounts do not have storage quota" in body
        ):
            raise RuntimeError(
                "Service accounts cannot store files in My Drive. "
                "Prefer OAuth (python authorize_google_drive.py) for My Drive folders, "
                "or use a Shared drive folder with the service account. "
                f"Original error: {exc}"
            ) from exc
        raise

    file_id = created.get("id")
    link = created.get("webViewLink")
    if not file_id or not link:
        raise RuntimeError(f"Drive create returned incomplete payload: {created}")
    return str(file_id), str(link)


def maybe_upload_generation_wav(
    *,
    filename: str,
    audio: bytes,
    google_drive_upload: bool,
    gdrive_folder_id: str | None,
    google_oauth_token_path: str | None = None,
    google_service_account_json: str | None = None,
) -> tuple[str | None, str | None]:
    """
    Upload when GOOGLE_DRIVE_UPLOAD is enabled.

    Prefers OAuth token when present.
    """
    if not google_drive_upload:
        return None, None
    if not gdrive_folder_id:
        raise RuntimeError("GOOGLE_DRIVE_UPLOAD=1 but GDRIVE_FOLDER_ID is unset")
    oauth_ready = bool(google_oauth_token_path and Path(google_oauth_token_path).exists())
    if not oauth_ready and not google_service_account_json:
        raise RuntimeError(
            "GOOGLE_DRIVE_UPLOAD=1 requires an OAuth token "
            "(run: python authorize_google_drive.py) or GOOGLE_SERVICE_ACCOUNT_JSON"
        )

    return upload_wav_to_drive(
        filename=filename,
        audio=audio,
        folder_id=gdrive_folder_id,
        oauth_token_path=google_oauth_token_path if oauth_ready else None,
        service_account_json=None if oauth_ready else google_service_account_json,
    )


def describe_auth_config(
    *,
    oauth_token_path: str | None,
    service_account_json: str | None,
) -> str:
    if oauth_token_path and Path(oauth_token_path).exists():
        return f"oauth token={oauth_token_path}"
    if oauth_token_path:
        return f"oauth token missing ({oauth_token_path}); run authorize_google_drive.py"
    if service_account_json:
        return f"service_account={service_account_json}"
    return "none"
