from __future__ import annotations

import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# Allow running as `python -m worker.tts_worker` from repo root.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mcp_server import db
from mcp_server.settings import get_settings
from worker.engine import TTSEngine


def _maybe_upload_to_drive(filename: str, audio: bytes, settings) -> tuple[str | None, str | None]:
    if not settings.google_drive_upload:
        return None, None
    if not settings.google_service_account_json:
        print("GOOGLE_DRIVE_UPLOAD=1 but GOOGLE_SERVICE_ACCOUNT_JSON is unset; skipping upload.")
        return None, None
    if not settings.gdrive_folder_id:
        print("GOOGLE_DRIVE_UPLOAD=1 but GDRIVE_FOLDER_ID is unset; skipping upload.")
        return None, None

    try:
        from google.oauth2 import service_account
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaInMemoryUpload
    except ImportError:
        print("google-api-python-client not installed; skipping Drive upload.")
        return None, None

    creds = service_account.Credentials.from_service_account_file(
        settings.google_service_account_json,
        scopes=["https://www.googleapis.com/auth/drive.file"],
    )
    service = build("drive", "v3", credentials=creds, cache_discovery=False)
    media = MediaInMemoryUpload(audio, mimetype="audio/wav", resumable=False)
    meta = {
        "name": filename,
        "parents": [settings.gdrive_folder_id],
    }
    created = (
        service.files()
        .create(body=meta, media_body=media, fields="id, webViewLink")
        .execute()
    )
    return created.get("id"), created.get("webViewLink")


def _filename_for(job: dict, voice_name: str) -> str:
    short = job["id"].replace("-", "")[:8]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    safe_voice = "".join(c if c.isalnum() or c in "-_" else "_" for c in voice_name)[:40]
    return f"{safe_voice}_{short}_{stamp}.wav"


def process_job(engine: TTSEngine, job: dict, settings) -> None:
    generation_id = job["id"]
    print(f"Processing generation {generation_id} ({job['kind']})")
    voice = db.get_voice_with_audio(job["voice_id"])
    if not voice:
        db.fail_generation(generation_id, f"Voice not found: {job['voice_id']}")
        return

    def on_progress(p: float) -> None:
        db.update_generation_progress(generation_id, min(max(p, 0.0), 0.99))

    try:
        audio = engine.synthesize_segments(
            voice_id=voice["id"],
            ref_audio=voice["ref_audio"],
            ref_text=voice["ref_text"],
            segments=job["segments"],
            language=job.get("language") or "Auto",
            progress_cb=on_progress,
        )
        filename = _filename_for(job, voice["name"])
        drive_id, drive_link = _maybe_upload_to_drive(filename, audio, settings)
        db.complete_generation(
            generation_id,
            output_audio=audio,
            output_filename=filename,
            drive_file_id=drive_id,
            drive_web_link=drive_link,
        )
        print(f"Completed {generation_id} -> {filename} ({len(audio)} bytes)")
        if drive_link:
            print(f"Drive link: {drive_link}")
    except Exception as exc:  # noqa: BLE001
        print(f"Failed {generation_id}: {exc}")
        db.fail_generation(generation_id, f"{type(exc).__name__}: {exc}")


def main() -> None:
    settings = get_settings()
    db.init_schema()
    engine = TTSEngine(settings.model_path)
    print(f"Worker polling every {settings.poll_interval_sec}s...")
    while True:
        job = db.claim_next_queued_job()
        if job is None:
            time.sleep(settings.poll_interval_sec)
            continue
        process_job(engine, job, settings)


if __name__ == "__main__":
    main()
