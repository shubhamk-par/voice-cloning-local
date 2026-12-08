"""
Upload completed generation WAVs from Postgres to Google Drive.

Uses .env:
  DATABASE_URL
  GDRIVE_FOLDER_ID
  GOOGLE_SERVICE_ACCOUNT_JSON
  GDRIVE_FOLDER_NAME (label only)

Usage:
  python upload_generations_to_drive.py
  python upload_generations_to_drive.py --force
  python upload_generations_to_drive.py --generation-id 5da5ae61-9b34-44df-b80e-603143b85400
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mcp_server import db
from mcp_server.drive import describe_auth_config, upload_wav_to_drive
from mcp_server.settings import get_settings


def list_completed_generations(
    *,
    only_missing_drive: bool,
    generation_id: str | None,
) -> list[dict]:
    clauses = ["g.status = 'completed'", "g.output_audio IS NOT NULL"]
    params: list[object] = []

    if generation_id:
        clauses.append("g.id = %s")
        params.append(generation_id)
    elif only_missing_drive:
        clauses.append("(g.drive_web_link IS NULL OR g.drive_web_link = '')")

    where = " AND ".join(clauses)
    sql = f"""
        SELECT g.id, g.output_filename, g.drive_file_id, g.drive_web_link,
               length(g.output_audio) AS audio_bytes, v.name AS voice_name
        FROM generations g
        JOIN voices v ON v.id = g.voice_id
        WHERE {where}
        ORDER BY g.created_at ASC
    """
    with db.db_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def fetch_audio(generation_id: str) -> tuple[bytes, str]:
    row = db.get_generation_audio(generation_id)
    if not row or not row["output_audio"]:
        raise RuntimeError(f"No audio for generation {generation_id}")
    filename = row["output_filename"] or f"{generation_id}.wav"
    return row["output_audio"], filename


def set_drive_links(generation_id: str, drive_file_id: str, drive_web_link: str) -> None:
    with db.db_conn() as conn:
        conn.execute(
            """
            UPDATE generations
            SET drive_file_id = %s,
                drive_web_link = %s,
                error = NULL,
                updated_at = NOW()
            WHERE id = %s
            """,
            (drive_file_id, drive_web_link, generation_id),
        )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Upload completed generation WAVs from Postgres to Google Drive."
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-upload even if drive_web_link is already set.",
    )
    parser.add_argument(
        "--generation-id",
        help="Upload only this generation UUID.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List matching generations without uploading.",
    )
    args = parser.parse_args()

    settings = get_settings()
    if not settings.gdrive_folder_id:
        raise SystemExit("GDRIVE_FOLDER_ID is required in .env")

    token_exists = bool(
        settings.google_oauth_token_path and Path(settings.google_oauth_token_path).exists()
    )
    if not token_exists and not settings.google_service_account_json:
        raise SystemExit(
            "No Drive credentials found.\n"
            "Prefer OAuth:\n"
            "  1) set GOOGLE_OAUTH_CLIENT_SECRETS\n"
            "  2) python authorize_google_drive.py\n"
            "Or set GOOGLE_SERVICE_ACCOUNT_JSON (Shared drive required)."
        )

    rows = list_completed_generations(
        only_missing_drive=not args.force,
        generation_id=args.generation_id,
    )

    if not rows:
        print("No matching completed generations to upload.")
        return

    auth = describe_auth_config(
        oauth_token_path=settings.google_oauth_token_path,
        service_account_json=settings.google_service_account_json,
    )
    print(f"Folder: {settings.gdrive_folder_name} ({settings.gdrive_folder_id})")
    print(f"Auth: {auth}")
    print(f"Matched: {len(rows)} generation(s)")
    print()

    if args.dry_run:
        for row in rows:
            print(
                f"- {row['id']} | {row['output_filename']} | "
                f"{row['audio_bytes']} bytes | drive={row['drive_web_link'] or '-'}"
            )
        return

    ok = 0
    failed = 0

    for row in rows:
        gid = str(row["id"])
        try:
            audio, filename = fetch_audio(gid)
            print(f"Uploading {filename} ({len(audio)} bytes) ...", flush=True)
            file_id, link = upload_wav_to_drive(
                filename=filename,
                audio=audio,
                folder_id=settings.gdrive_folder_id,
                oauth_token_path=settings.google_oauth_token_path if token_exists else None,
                service_account_json=(
                    None if token_exists else settings.google_service_account_json
                ),
            )
            set_drive_links(gid, file_id, link)
            ok += 1
            print(f"  OK  {link}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"  FAIL {gid}: {type(exc).__name__}: {exc}")

    print()
    print(f"Done. uploaded={ok} failed={failed}")


if __name__ == "__main__":
    main()
