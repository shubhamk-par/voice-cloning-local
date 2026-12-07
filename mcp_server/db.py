from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from mcp_server.settings import get_settings

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def connect() -> psycopg.Connection:
    settings = get_settings()
    return psycopg.connect(settings.database_url, row_factory=dict_row)


@contextmanager
def db_conn() -> Iterator[psycopg.Connection]:
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_schema() -> None:
    sql = SCHEMA_PATH.read_text(encoding="utf-8")
    with db_conn() as conn:
        conn.execute(sql)


def list_authorized_voices() -> list[dict[str, Any]]:
    with db_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, name, ref_text, authorized, created_at
            FROM voices
            WHERE authorized = TRUE
            ORDER BY created_at DESC
            """
        ).fetchall()
    return [_serialize_voice(r) for r in rows]


def get_voice(voice_id: str | UUID) -> dict[str, Any] | None:
    with db_conn() as conn:
        row = conn.execute(
            "SELECT id, name, ref_text, authorized, created_at FROM voices WHERE id = %s",
            (str(voice_id),),
        ).fetchone()
    return _serialize_voice(row) if row else None


def get_voice_with_audio(voice_id: str | UUID) -> dict[str, Any] | None:
    with db_conn() as conn:
        row = conn.execute(
            """
            SELECT id, name, ref_text, authorized, created_at, ref_audio
            FROM voices WHERE id = %s
            """,
            (str(voice_id),),
        ).fetchone()
    if not row:
        return None
    out = _serialize_voice(row)
    out["ref_audio"] = bytes(row["ref_audio"])
    return out


def register_voice(
    name: str,
    ref_text: str,
    ref_audio: bytes,
    authorized: bool = True,
) -> dict[str, Any]:
    with db_conn() as conn:
        row = conn.execute(
            """
            INSERT INTO voices (name, ref_text, ref_audio, authorized)
            VALUES (%s, %s, %s, %s)
            RETURNING id, name, ref_text, authorized, created_at
            """,
            (name, ref_text, ref_audio, authorized),
        ).fetchone()
    return _serialize_voice(row)


def create_generation(
    voice_id: str | UUID,
    kind: str,
    segments: list[dict[str, Any]],
    language: str = "Auto",
) -> dict[str, Any]:
    with db_conn() as conn:
        row = conn.execute(
            """
            INSERT INTO generations (voice_id, kind, status, segments, language, progress)
            VALUES (%s, %s, 'queued', %s, %s, 0)
            RETURNING id, voice_id, kind, status, segments, language, output_filename,
                      error, progress, drive_file_id, drive_web_link, created_at, updated_at
            """,
            (str(voice_id), kind, Jsonb(segments), language),
        ).fetchone()
    return _serialize_generation(row)


def get_generation(generation_id: str | UUID) -> dict[str, Any] | None:
    with db_conn() as conn:
        row = conn.execute(
            """
            SELECT g.id, g.voice_id, g.kind, g.status, g.segments, g.language,
                   g.output_filename, g.error, g.progress, g.drive_file_id, g.drive_web_link,
                   g.created_at, g.updated_at, v.name AS voice_name
            FROM generations g
            JOIN voices v ON v.id = g.voice_id
            WHERE g.id = %s
            """,
            (str(generation_id),),
        ).fetchone()
    return _serialize_generation(row) if row else None


def get_generation_audio(generation_id: str | UUID) -> dict[str, Any] | None:
    with db_conn() as conn:
        row = conn.execute(
            """
            SELECT id, status, output_audio, output_filename
            FROM generations WHERE id = %s
            """,
            (str(generation_id),),
        ).fetchone()
    if not row:
        return None
    audio = row["output_audio"]
    return {
        "id": str(row["id"]),
        "status": row["status"],
        "output_filename": row["output_filename"],
        "output_audio": bytes(audio) if audio is not None else None,
    }


def claim_next_queued_job() -> dict[str, Any] | None:
    """Atomically claim the oldest queued generation."""
    with db_conn() as conn:
        row = conn.execute(
            """
            WITH next_job AS (
                SELECT id
                FROM generations
                WHERE status = 'queued'
                ORDER BY created_at ASC
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            UPDATE generations g
            SET status = 'running', progress = 0.01, updated_at = NOW()
            FROM next_job
            WHERE g.id = next_job.id
            RETURNING g.id, g.voice_id, g.kind, g.status, g.segments, g.language,
                      g.output_filename, g.error, g.progress, g.drive_file_id,
                      g.drive_web_link, g.created_at, g.updated_at
            """
        ).fetchone()
    return _serialize_generation(row) if row else None


def update_generation_progress(generation_id: str | UUID, progress: float) -> None:
    with db_conn() as conn:
        conn.execute(
            """
            UPDATE generations
            SET progress = %s, updated_at = NOW()
            WHERE id = %s
            """,
            (progress, str(generation_id)),
        )


def complete_generation(
    generation_id: str | UUID,
    output_audio: bytes,
    output_filename: str,
    drive_file_id: str | None = None,
    drive_web_link: str | None = None,
) -> None:
    with db_conn() as conn:
        conn.execute(
            """
            UPDATE generations
            SET status = 'completed',
                progress = 1.0,
                output_audio = %s,
                output_filename = %s,
                drive_file_id = %s,
                drive_web_link = %s,
                error = NULL,
                updated_at = NOW()
            WHERE id = %s
            """,
            (output_audio, output_filename, drive_file_id, drive_web_link, str(generation_id)),
        )


def fail_generation(generation_id: str | UUID, error: str) -> None:
    with db_conn() as conn:
        conn.execute(
            """
            UPDATE generations
            SET status = 'failed', error = %s, updated_at = NOW()
            WHERE id = %s
            """,
            (error, str(generation_id)),
        )


def _serialize_voice(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "ref_text": row["ref_text"],
        "authorized": bool(row["authorized"]),
        "created_at": _iso(row["created_at"]),
    }


def _serialize_generation(row: dict[str, Any]) -> dict[str, Any]:
    segments = row["segments"]
    if isinstance(segments, str):
        segments = json.loads(segments)
    out: dict[str, Any] = {
        "id": str(row["id"]),
        "voice_id": str(row["voice_id"]),
        "kind": row["kind"],
        "status": row["status"],
        "segments": segments,
        "language": row["language"],
        "output_filename": row.get("output_filename"),
        "error": row.get("error"),
        "progress": float(row.get("progress") or 0),
        "drive_file_id": row.get("drive_file_id"),
        "drive_web_link": row.get("drive_web_link"),
        "created_at": _iso(row["created_at"]),
        "updated_at": _iso(row["updated_at"]),
    }
    if "voice_name" in row and row["voice_name"] is not None:
        out["voice_name"] = row["voice_name"]
    return out


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()
