"""
Register a voice profile directly into Postgres (bypasses Claude base64 size limits).

Usage:
  python register_voice_cli.py --audio sandeepmahesh.wav --name "Sandeep Voice" --ref-text-file ref_text.txt
  python register_voice_cli.py --audio Voice.wav --name "MyVoice" --ref-text "Exact words spoken..." --seconds 10
"""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mcp_server import db


def load_trimmed_wav_bytes(path: Path, seconds: float) -> bytes:
    wav, sr = sf.read(str(path), always_2d=False)
    wav = np.asarray(wav, dtype=np.float32)
    if wav.ndim > 1:
        wav = np.mean(wav, axis=-1).astype(np.float32)

    max_samples = int(sr * max(seconds, 0.5))
    if wav.shape[0] > max_samples:
        wav = wav[:max_samples]

    # Peak-normalize lightly so quiet clips still clone well
    peak = float(np.max(np.abs(wav))) if wav.size else 0.0
    if peak > 1e-6:
        wav = (wav / peak) * 0.95

    buf = io.BytesIO()
    sf.write(buf, wav, sr, format="WAV")
    return buf.getvalue()


def main() -> None:
    parser = argparse.ArgumentParser(description="Register a voice into the Qwen3-TTS MCP database.")
    parser.add_argument("--audio", required=True, help="Path to reference WAV/MP3")
    parser.add_argument("--name", required=True, help="Voice profile name (unique)")
    parser.add_argument("--ref-text", default=None, help="Exact transcript of the (trimmed) reference audio")
    parser.add_argument("--ref-text-file", default=None, help="UTF-8 file with transcript")
    parser.add_argument(
        "--seconds",
        type=float,
        default=10.0,
        help="Keep only the first N seconds (default 10). Cloning does not need a full minute.",
    )
    parser.add_argument("--unauthorized", action="store_true", help="Set authorized=false")
    args = parser.parse_args()

    audio_path = Path(args.audio)
    if not audio_path.exists():
        raise SystemExit(f"Audio not found: {audio_path}")

    ref_text = args.ref_text
    if args.ref_text_file:
        ref_text = Path(args.ref_text_file).read_text(encoding="utf-8").strip()
    if not ref_text:
        raise SystemExit("Provide --ref-text or --ref-text-file")

    print(f"Loading {audio_path} (trim to {args.seconds}s, mono)...")
    audio_bytes = load_trimmed_wav_bytes(audio_path, args.seconds)
    print(f"Reference audio size after trim: {len(audio_bytes)} bytes")

    db.init_schema()
    voice = db.register_voice(
        name=args.name.strip(),
        ref_text=ref_text.strip(),
        ref_audio=audio_bytes,
        authorized=not args.unauthorized,
    )
    print("Registered voice:")
    print(f"  id:   {voice['id']}")
    print(f"  name: {voice['name']}")
    print(f"  authorized: {voice['authorized']}")
    print("In Claude, run: list_voices  then use this voice_id for generate_humanized_speech.")


if __name__ == "__main__":
    main()
