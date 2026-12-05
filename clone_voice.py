"""
Local voice clone with Qwen3-TTS Base model.

Usage:
  python clone_voice.py --ref my_voice.wav --ref-text "Exact words in the recording." --text "Hello, this is my cloned voice."
  python clone_voice.py --ref my_voice.wav --ref-text "..." --text "Line one." --text "Line two."
"""

from __future__ import annotations

import argparse
from pathlib import Path

import soundfile as sf
import torch
from qwen_tts import Qwen3TTSModel


def pick_device() -> tuple[str, torch.dtype, str]:
    """Prefer CUDA, then Apple MPS, otherwise CPU.


    Voice clone on Mac MPS needs float32 (float16 can produce NaN probabilities).
    """
    if torch.cuda.is_available():
        total_gb = torch.cuda.get_device_properties(0).total_memory / (1024**3)
        # 0.6B Base needs ~2.5GB+ in BF16 with overhead; skip tiny/old GPUs.
        if total_gb >= 4:
            return "cuda:0", torch.bfloat16, "sdpa"
    if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        return "mps", torch.float32, "sdpa"
    return "cpu", torch.float32, "sdpa"


def main() -> None:
    parser = argparse.ArgumentParser(description="Clone a voice and synthesize speech with Qwen3-TTS.")
    parser.add_argument("--ref", required=True, help="Path to your reference WAV/MP3 (3–10s clean speech).")
    parser.add_argument(
        "--ref-text",
        default=None,
        help="Exact transcript of the reference audio. Strongly recommended for best quality.",
    )
    parser.add_argument(
        "--ref-text-file",
        default=None,
        help="Path to a UTF-8 text file with the reference transcript (use for long scripts).",
    )
    parser.add_argument(
        "--text",
        action="append",
        default=None,
        help="Text to speak with the cloned voice. Pass multiple times for batch.",
    )
    parser.add_argument(
        "--text-file",
        default=None,
        help="Path to a UTF-8 text file with lines/paragraphs to synthesize.",
    )
    parser.add_argument("--language", default="Auto", help="Language, e.g. English / Auto")
    parser.add_argument(
        "--model",
        default="Qwen/Qwen3-TTS-12Hz-0.6B-Base",
        help="HF model id or local folder. Use 1.7B-Base if you have a stronger GPU.",
    )
    parser.add_argument("--out", default="output_clone.wav", help="Output path (or prefix for batch).")
    parser.add_argument(
        "--x-vector-only",
        action="store_true",
        help="Skip ref-text (lower quality). Only use if you have no transcript.",
    )
    args = parser.parse_args()

    ref_path = Path(args.ref)
    if not ref_path.exists():
        raise SystemExit(f"Reference audio not found: {ref_path}")

    ref_text = args.ref_text
    if args.ref_text_file:
        ref_text = Path(args.ref_text_file).read_text(encoding="utf-8").strip()

    if not args.x_vector_only and not ref_text:
        raise SystemExit("Provide --ref-text / --ref-text-file, or pass --x-vector-only.")

    texts: list[str] = list(args.text or [])
    if args.text_file:
        raw = Path(args.text_file).read_text(encoding="utf-8").strip()
        # One paragraph per blank-line block; fall back to whole file.
        blocks = [b.strip().replace("\n", " ") for b in raw.split("\n\n") if b.strip()]
        texts.extend(blocks or [raw])

    if not texts:
        raise SystemExit("Provide --text and/or --text-file with content to synthesize.")

    device_map, dtype, attn = pick_device()
    print(f"Loading {args.model} on {device_map} ({dtype})...")

    model = Qwen3TTSModel.from_pretrained(
        args.model,
        device_map=device_map,
        dtype=dtype,
        attn_implementation=attn,
    )

    # Build the clone once, then reuse for every line (faster + consistent voice).
    print("Building voice clone prompt from reference audio...")
    prompt = model.create_voice_clone_prompt(
        ref_audio=str(ref_path),
        ref_text=ref_text,
        x_vector_only_mode=args.x_vector_only,
    )

    languages = [args.language] * len(texts)

    print(f"Generating {len(texts)} clip(s)...")
    wavs, sr = model.generate_voice_clone(
        text=texts if len(texts) > 1 else texts[0],
        language=languages if len(texts) > 1 else languages[0],
        voice_clone_prompt=prompt,
        max_new_tokens=2048,
    )

    out = Path(args.out)
    if len(texts) == 1:
        sf.write(str(out), wavs[0], sr)
        print(f"Saved: {out.resolve()}")
    else:
        stem, suffix = out.stem, out.suffix or ".wav"
        for i, wav in enumerate(wavs, start=1):
            path = out.with_name(f"{stem}_{i}{suffix}")
            sf.write(str(path), wav, sr)
            print(f"Saved: {path.resolve()}")


if __name__ == "__main__":
    main()
