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
from mcp_server.drive import describe_auth_config, maybe_upload_generation_wav
from mcp_server.settings import get_settings
from worker.engine import TTSEngine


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

        drive_id: str | None = None
        drive_link: str | None = None
        drive_error: str | None = None
        if settings.google_drive_upload:
            print(f"Uploading {filename} to Google Drive folder {settings.gdrive_folder_id}...")
            try:
                drive_id, drive_link = maybe_upload_generation_wav(
                    filename=filename,
                    audio=audio,
                    google_drive_upload=True,
                    gdrive_folder_id=settings.gdrive_folder_id,
                    google_oauth_token_path=settings.google_oauth_token_path,
                    google_service_account_json=settings.google_service_account_json,
                )
            except Exception as exc:  # noqa: BLE001
                # Keep the WAV in Postgres even if Drive upload fails.
                drive_error = f"{type(exc).__name__}: {exc}"
                print(f"Drive upload failed for {generation_id}: {drive_error}")

        db.complete_generation(
            generation_id,
            output_audio=audio,
            output_filename=filename,
            drive_file_id=drive_id,
            drive_web_link=drive_link,
        )
        if drive_error:
            # Surface upload failure without wiping completed audio.
            with db.db_conn() as conn:
                conn.execute(
                    """
                    UPDATE generations
                    SET error = %s, updated_at = NOW()
                    WHERE id = %s
                    """,
                    (f"Drive upload failed: {drive_error}", str(generation_id)),
                )

        print(f"Completed {generation_id} -> {filename} ({len(audio)} bytes)")
        if drive_link:
            print(f"Drive link: {drive_link}")
        elif settings.google_drive_upload:
            print("WARNING: completed without drive_web_link; Claude will not get a Drive URL.")
    except Exception as exc:  # noqa: BLE001
        print(f"Failed {generation_id}: {exc}")
        db.fail_generation(generation_id, f"{type(exc).__name__}: {exc}")


def main() -> None:
    settings = get_settings()
    db.init_schema()
    if settings.google_drive_upload:
        auth = describe_auth_config(
            oauth_token_path=settings.google_oauth_token_path,
            service_account_json=settings.google_service_account_json,
        )
        print(f"Drive upload: ON -> folder={settings.gdrive_folder_id} auth={auth}")
    else:
        print("Drive upload: OFF")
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
