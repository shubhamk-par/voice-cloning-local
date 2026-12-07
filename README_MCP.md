# Qwen3-TTS Remote MCP (Claude.ai Connectors)

Remote Streamable-HTTP MCP server that queues voice-clone / humanized-speech jobs in Postgres. A separate worker on your TTS machine runs Qwen3-TTS. Claude.ai then saves the WAV into Google Drive via the official Drive connector.

## Architecture

1. **MCP server** — public HTTPS `/mcp` + `/files/{id}.wav` (API key required)
2. **Postgres** — `voices` + `generations` queue
3. **TTS worker** — polls `queued` jobs, generates WAV, stores audio in Postgres
4. **Claude.ai** — TTS MCP + Google Drive connectors in the same chat

## 1. Install dependencies

From the repo root (use the same Python env that already has `qwen-tts` on the worker machine):

```bash
pip install -r requirements-mcp.txt
# On the TTS worker machine, also install the model stack:
# pip install -U qwen-tts torch soundfile
# optional worker Drive upload fallback:
# pip install google-api-python-client google-auth
```

Copy env:

```bash
cp .env.example .env
# edit MCP_API_KEY, DATABASE_URL, PUBLIC_BASE_URL, MODEL_PATH
```

## 2. Start MCP server (Machine A — must be tunnelable)

```bash
cd /path/to/Qwen3-TTS
python -m mcp_server.server
```

Expose HTTPS on port 443 for Claude.ai (Cloudflare quick tunnel example):

```bash
cloudflared tunnel --url http://127.0.0.1:8000
```

Set `PUBLIC_BASE_URL` in `.env` to the printed `https://....trycloudflare.com` value and restart the MCP server.

Health check:

```bash
curl -s http://127.0.0.1:8000/health
```

## 3. Start TTS worker (Machine B — has the model)

```bash
cd /path/to/Qwen3-TTS
python -m worker.tts_worker
```

Both machines need the same `DATABASE_URL` in `.env`.

## 4. Add Claude.ai custom connector

1. Claude.ai → **Settings → Connectors → Add custom connector**
2. URL: `https://YOUR_PUBLIC_HOST/mcp`
3. Auth: API key / request header  
   - Header: `Authorization`  
   - Value: `Bearer YOUR_MCP_API_KEY`
4. Connect **Google Drive** from the connectors directory
5. In a chat, enable **both** connectors
6. Use the `speech-humanizer` skill

## 5. Typical Claude prompt

> Humanize this script, generate audio with my authorized voice, poll until complete, then upload the WAV into Google Drive folder **Voice Cloning Outputs**.

Claude should:

1. `list_voices`
2. `generate_humanized_speech` (or `generate_speech`)
3. Poll `get_generation_status`
4. `download_generation_audio` (if small enough)
5. Upload via Google Drive connector
6. Return the Drive link

## MCP tools

| Tool | Purpose |
|------|---------|
| `list_voices` | Authorized voice profiles |
| `register_voice` | Add voice (base64 ref audio + transcript) |
| `generate_humanized_speech` | Queue segmented humanized job |
| `generate_speech` | Queue simple text job |
| `get_generation_status` | Status + Drive handoff fields |
| `download_generation_audio` | Base64 WAV (≤15MB) or URL |
| `humanize_script_plan` | Segment schema helper |

## Notes

- Claude.ai cannot reach private LAN IPs; a public HTTPS tunnel is required.
- Custom MCP servers do **not** support Anthropic’s automatic “send file to app” bridge — Drive upload is a second connector step (handled by the skill).
- Optional: set `GOOGLE_DRIVE_UPLOAD=1`, `GDRIVE_FOLDER_ID`, and `GOOGLE_SERVICE_ACCOUNT_JSON` so the worker uploads large files itself and fills `drive_web_link`.
