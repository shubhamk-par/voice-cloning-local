---
title: Qwen3-TTS Demo
emoji: 🎙️
colorFrom: blue
colorTo: purple
sdk: gradio
sdk_version: 5.33.0
app_file: app.py
pinned: false
license: apache-2.0
suggested_hardware: zero-a10g
---

`pip` and `huggingface-cli` are missing/outdated on your Mac setup. Use these instead:

### 1. Install / update packages with `uv`

```bash
uv pip install -U qwen-tts soundfile huggingface_hub
```

(Or: `python -m pip install -U qwen-tts soundfile huggingface_hub`)

### 2. Download the model with `hf` (not `huggingface-cli`)

```bash
hf download Qwen/Qwen3-TTS-12Hz-1.7B-Base --local-dir ./Qwen3-TTS-12Hz-1.7B-Base
```

If `hf` is also “command not found”:

```bash
uvx hf download Qwen/Qwen3-TTS-12Hz-1.7B-Base --local-dir ./Qwen3-TTS-12Hz-1.7B-Base
```

### 3. Run clone (after download)

```bash
python clone_voice.py \
  --ref Voice.wav \
  --ref-text-file ref_text.txt \
  --text "Hello, this is my cloned voice on Mac." \
  --language English \
  --model ./Qwen3-TTS-12Hz-1.7B-Base \
  --out output_clone.wav
```

**Skip download if you want** — first run of `clone_voice.py` with `--model Qwen/Qwen3-TTS-12Hz-1.7B-Base` will download automatically:

```bash
python clone_voice.py \
  --ref Voice.wav \
  --ref-text-file ref_text.txt \
  --text "Hello, this is my cloned voice on Mac." \
  --language English \
  --out output_clone.wav
```
