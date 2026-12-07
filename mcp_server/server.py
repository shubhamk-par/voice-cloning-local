from __future__ import annotations

import base64
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse

try:
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp < 2
    from mcp.server.fastmcp import FastMCP as _Server  # type: ignore

from mcp_server import db
from mcp_server.settings import get_settings

settings = get_settings()

mcp = _Server(
    "Qwen3-TTS Humanized Speech",
    version="0.1.0",
    instructions=(
        "Voice clone and humanized speech generation. "
        "Use list_voices, generate_humanized_speech, get_generation_status, "
        "then upload the WAV to Google Drive via the Drive connector."
    ),
)


def _drive_handoff(generation: dict[str, Any]) -> dict[str, Any]:
    filename = generation.get("output_filename") or f"{generation['id']}.wav"
    folder = settings.gdrive_folder_name
    folder_id = settings.gdrive_folder_id
    audio_url = f"{settings.public_base_url}/files/{generation['id']}"
    instructions = (
        "After generation completes, use the Google Drive connector to upload this WAV "
        f"into folder '{folder}'"
        + (f" (folder id: {folder_id})" if folder_id else "")
        + f" as '{filename}'. Prefer download_generation_audio for files under 15MB; "
        "otherwise open audio_url or use drive_web_link if the worker already uploaded."
    )
    return {
        "audio_url": audio_url if generation["status"] == "completed" else None,
        "filename": filename if generation["status"] == "completed" else None,
        "mime_type": "audio/wav",
        "suggested_drive_folder": folder,
        "suggested_drive_folder_id": folder_id,
        "drive_upload_instructions": instructions,
        "drive_file_id": generation.get("drive_file_id"),
        "drive_web_link": generation.get("drive_web_link"),
    }


@mcp.tool()
def list_voices() -> dict[str, Any]:
    """List authorized voice profiles available for cloning."""
    voices = db.list_authorized_voices()
    return {"voices": voices, "count": len(voices)}


@mcp.tool()
def register_voice(
    name: str,
    ref_text: str,
    ref_audio_base64: str,
    authorized: bool = True,
) -> dict[str, Any]:
    """Register a new voice profile from base64-encoded reference audio and its transcript."""
    try:
        audio = base64.b64decode(ref_audio_base64, validate=False)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"Invalid ref_audio_base64: {exc}") from exc
    if not audio:
        raise ValueError("ref_audio_base64 decoded to empty bytes")
    if not name.strip():
        raise ValueError("name is required")
    if not ref_text.strip():
        raise ValueError("ref_text is required")

    voice = db.register_voice(
        name=name.strip(),
        ref_text=ref_text.strip(),
        ref_audio=audio,
        authorized=authorized,
    )
    return {"voice": voice}


@mcp.tool()
def generate_humanized_speech(
    voice_id: str,
    segments: list[dict[str, Any]],
    language: str = "Auto",
) -> dict[str, Any]:
    """
    Queue humanized speech generation for a voice.

    Each segment should include: id, text, emotion, speed, pause_after_ms, emphasis_words.
    """
    voice = db.get_voice(voice_id)
    if not voice:
        raise ValueError(f"Voice not found: {voice_id}")
    if not voice["authorized"]:
        raise ValueError(f"Voice is not authorized: {voice_id}")
    if not segments:
        raise ValueError("segments must be a non-empty list")

    normalized: list[dict[str, Any]] = []
    for i, seg in enumerate(segments):
        text = (seg.get("text") or "").strip()
        if not text:
            raise ValueError(f"segments[{i}].text is required")
        normalized.append(
            {
                "id": str(seg.get("id") or f"seg_{i + 1}"),
                "text": text,
                "emotion": seg.get("emotion") or "neutral",
                "speed": float(seg.get("speed") or 1.0),
                "pause_after_ms": int(seg.get("pause_after_ms") or 300),
                "emphasis_words": list(seg.get("emphasis_words") or []),
            }
        )

    generation = db.create_generation(
        voice_id=voice_id,
        kind="humanized",
        segments=normalized,
        language=language or "Auto",
    )
    return {
        "generation_id": generation["id"],
        "status": generation["status"],
        "message": "Queued. Poll get_generation_status until completed, then save to Google Drive.",
        **_drive_handoff(generation),
    }


@mcp.tool()
def generate_speech(
    voice_id: str,
    text: str,
    language: str = "Auto",
) -> dict[str, Any]:
    """Queue a simple (non-segmented) voice-clone generation."""
    voice = db.get_voice(voice_id)
    if not voice:
        raise ValueError(f"Voice not found: {voice_id}")
    if not voice["authorized"]:
        raise ValueError(f"Voice is not authorized: {voice_id}")
    if not text.strip():
        raise ValueError("text is required")

    segments = [
        {
            "id": "seg_1",
            "text": text.strip(),
            "emotion": "neutral",
            "speed": 1.0,
            "pause_after_ms": 0,
            "emphasis_words": [],
        }
    ]
    generation = db.create_generation(
        voice_id=voice_id,
        kind="plain",
        segments=segments,
        language=language or "Auto",
    )
    return {
        "generation_id": generation["id"],
        "status": generation["status"],
        "message": "Queued. Poll get_generation_status until completed.",
        **_drive_handoff(generation),
    }


@mcp.tool()
def get_generation_status(generation_id: str) -> dict[str, Any]:
    """Get generation status, progress, and Google Drive handoff fields."""
    generation = db.get_generation(generation_id)
    if not generation:
        raise ValueError(f"Generation not found: {generation_id}")
    return {
        "generation": generation,
        **_drive_handoff(generation),
    }


@mcp.tool()
def download_generation_audio(generation_id: str) -> dict[str, Any]:
    """
    Download completed audio as base64 when under size limit; otherwise return audio_url only.
    Use this before uploading via the Google Drive connector.
    """
    row = db.get_generation_audio(generation_id)
    if not row:
        raise ValueError(f"Generation not found: {generation_id}")
    if row["status"] != "completed" or not row["output_audio"]:
        raise ValueError(f"Generation is not completed yet (status={row['status']})")

    generation = db.get_generation(generation_id) or {"id": generation_id, "status": row["status"]}
    filename = row["output_filename"] or f"{generation_id}.wav"
    audio = row["output_audio"]
    handoff = _drive_handoff({**generation, "output_filename": filename, "status": "completed"})

    if len(audio) <= settings.max_base64_bytes:
        return {
            "generation_id": generation_id,
            "filename": filename,
            "mime_type": "audio/wav",
            "encoding": "base64",
            "size_bytes": len(audio),
            "audio_base64": base64.b64encode(audio).decode("ascii"),
            **handoff,
        }

    return {
        "generation_id": generation_id,
        "filename": filename,
        "mime_type": "audio/wav",
        "encoding": None,
        "size_bytes": len(audio),
        "audio_base64": None,
        "message": (
            f"Audio is {len(audio)} bytes which exceeds the base64 tool limit "
            f"({settings.max_base64_bytes}). Use audio_url or drive_web_link instead."
        ),
        **handoff,
    }


@mcp.tool()
def humanize_script_plan() -> dict[str, Any]:
    """Return the expected segment schema and an example for generate_humanized_speech."""
    return {
        "segment_fields": {
            "id": "string segment id",
            "text": "spoken text only (no SSML/stage directions)",
            "emotion": "e.g. warm, urgent, calm, excited",
            "speed": "relative float, 1.0 = normal",
            "pause_after_ms": "silence after segment in milliseconds",
            "emphasis_words": "list of words to emphasize (metadata; model may not apply directly)",
        },
        "example_segments": [
            {
                "id": "intro",
                "text": "That night, a strange silence filled the streets of Mathura.",
                "emotion": "ominous",
                "speed": 0.95,
                "pause_after_ms": 450,
                "emphasis_words": ["silence", "Mathura"],
            },
            {
                "id": "prophecy",
                "text": "King Kansa had been shaken by a mysterious prophecy.",
                "emotion": "tense",
                "speed": 1.0,
                "pause_after_ms": 350,
                "emphasis_words": ["prophecy"],
            },
        ],
        "drive_folder": settings.gdrive_folder_name,
        "drive_folder_id": settings.gdrive_folder_id,
        "notes": [
            "Claude should rewrite the user script into natural spoken segments first.",
            "Then call list_voices, generate_humanized_speech, poll get_generation_status.",
            "Finally upload the WAV to Google Drive using the Drive connector.",
        ],
    }


def _check_api_key(authorization: str | None, x_api_key: str | None) -> None:
    expected = settings.mcp_api_key
    token = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    elif x_api_key:
        token = x_api_key.strip()
    if not token or token != expected:
        raise HTTPException(status_code=401, detail="Unauthorized")


def _build_mcp_http_app():
    """Build Streamable HTTP app; works with mcp v1 FastMCP and mcp v2 MCPServer."""
    try:
        return mcp.streamable_http_app(
            json_response=True,
            stateless_http=True,
            host="0.0.0.0",
        )
    except TypeError:
        # mcp v1: transport kwargs lived on the constructor / settings
        return mcp.streamable_http_app()


mcp_http_app = _build_mcp_http_app()


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_schema()
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Qwen3-TTS MCP", lifespan=lifespan)


@app.middleware("http")
async def api_key_middleware(request: Request, call_next):
    if request.url.path in {"/health", "/docs", "/openapi.json"}:
        return await call_next(request)
    # Allow CORS preflight without auth
    if request.method == "OPTIONS":
        return await call_next(request)
    try:
        _check_api_key(
            request.headers.get("authorization"),
            request.headers.get("x-api-key"),
        )
    except HTTPException as exc:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
    return await call_next(request)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/files/{generation_id}")
@app.get("/files/{generation_id}.wav")
def download_file(generation_id: str) -> Response:
    gid = generation_id.removesuffix(".wav")
    row = db.get_generation_audio(gid)
    if not row or row["status"] != "completed" or not row["output_audio"]:
        raise HTTPException(status_code=404, detail="Audio not ready")
    filename = row["output_filename"] or f"{gid}.wav"
    return Response(
        content=row["output_audio"],
        media_type="audio/wav",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# MCP Streamable HTTP endpoint is /mcp (default).
app.mount("/", mcp_http_app)


def main() -> None:
    print(f"Initializing schema and starting MCP on {settings.host}:{settings.port}")
    print(f"MCP endpoint: {settings.public_base_url}/mcp")
    uvicorn.run(
        "mcp_server.server:app",
        host=settings.host,
        port=settings.port,
        reload=False,
    )


if __name__ == "__main__":
    main()
