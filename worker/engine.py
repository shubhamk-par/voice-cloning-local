from __future__ import annotations

import io
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
import torch
from qwen_tts import Qwen3TTSModel


def pick_device() -> tuple[str, torch.dtype, str]:
    """Prefer CUDA, then Apple MPS, otherwise CPU."""
    if torch.cuda.is_available():
        total_gb = torch.cuda.get_device_properties(0).total_memory / (1024**3)
        if total_gb >= 4:
            return "cuda:0", torch.bfloat16, "sdpa"
    if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        return "mps", torch.float32, "sdpa"
    return "cpu", torch.float32, "sdpa"


class TTSEngine:
    def __init__(self, model_path: str):
        device_map, dtype, attn = pick_device()
        print(f"Loading TTS model {model_path} on {device_map} ({dtype})...")
        self.model = Qwen3TTSModel.from_pretrained(
            model_path,
            device_map=device_map,
            dtype=dtype,
            attn_implementation=attn,
        )
        self._prompt_cache: dict[str, Any] = {}

    def _get_prompt(self, voice_id: str, ref_audio_path: str, ref_text: str) -> Any:
        cached = self._prompt_cache.get(voice_id)
        if cached is not None:
            return cached
        prompt = self.model.create_voice_clone_prompt(
            ref_audio=ref_audio_path,
            ref_text=ref_text,
            x_vector_only_mode=False,
        )
        self._prompt_cache[voice_id] = prompt
        return prompt

    def synthesize_segments(
        self,
        voice_id: str,
        ref_audio: bytes,
        ref_text: str,
        segments: list[dict[str, Any]],
        language: str = "Auto",
        progress_cb=None,
    ) -> bytes:
        """Generate speech for segments and concatenate with pause_after_ms silence."""
        with tempfile.TemporaryDirectory(prefix="qwen3tts_") as tmp:
            ref_path = Path(tmp) / "ref.wav"
            ref_path.write_bytes(ref_audio)
            prompt = self._get_prompt(voice_id, str(ref_path), ref_text)

            texts = [s["text"] for s in segments]
            langs = [language] * len(texts)
            wavs, sr = self.model.generate_voice_clone(
                text=texts if len(texts) > 1 else texts[0],
                language=langs if len(texts) > 1 else langs[0],
                voice_clone_prompt=prompt,
                max_new_tokens=2048,
            )
            if not isinstance(wavs, list):
                wavs = [wavs]

            pieces: list[np.ndarray] = []
            total = max(len(segments), 1)
            for i, (seg, wav) in enumerate(zip(segments, wavs)):
                audio = np.asarray(wav, dtype=np.float32)
                if audio.ndim > 1:
                    audio = np.mean(audio, axis=-1).astype(np.float32)
                pieces.append(audio)
                pause_ms = int(seg.get("pause_after_ms") or 0)
                if pause_ms > 0 and i < len(segments) - 1:
                    n = int(sr * (pause_ms / 1000.0))
                    if n > 0:
                        pieces.append(np.zeros(n, dtype=np.float32))
                if progress_cb:
                    progress_cb(0.1 + 0.85 * ((i + 1) / total))

            combined = np.concatenate(pieces) if pieces else np.zeros(1, dtype=np.float32)
            buf = io.BytesIO()
            sf.write(buf, combined, sr, format="WAV")
            return buf.getvalue()
