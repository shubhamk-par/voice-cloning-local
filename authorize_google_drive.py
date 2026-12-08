"""
One-time Google Drive OAuth login (uses your My Drive quota).

1. Google Cloud Console → APIs & Services → Credentials
2. Create OAuth client ID → Application type: Desktop app
3. Download JSON → save as google_oauth_client_secrets.json (or set path in .env)
4. Enable Google Drive API
5. Run:
     python authorize_google_drive.py

This writes google_drive_token.json (refresh token). Keep it private.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mcp_server.drive import authorize_oauth
from mcp_server.settings import get_settings


def main() -> None:
    parser = argparse.ArgumentParser(description="Authorize Google Drive OAuth for uploads.")
    parser.add_argument(
        "--client-secrets",
        help="Path to OAuth Desktop client secrets JSON "
        "(default: GOOGLE_OAUTH_CLIENT_SECRETS from .env)",
    )
    parser.add_argument(
        "--token",
        help="Where to save the token JSON (default: GOOGLE_OAUTH_TOKEN_PATH)",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Print the URL instead of opening a browser automatically.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8090,
        help="Local redirect port (must match Authorized redirect URI). Default: 8090",
    )
    args = parser.parse_args()

    settings = get_settings()
    secrets = args.client_secrets or settings.google_oauth_client_secrets
    token = args.token or settings.google_oauth_token_path or str(ROOT / "google_drive_token.json")

    if not secrets:
        raise SystemExit(
            "Missing OAuth client secrets.\n"
            "Set GOOGLE_OAUTH_CLIENT_SECRETS in .env, or pass --client-secrets PATH.\n"
            "Create a Desktop OAuth client in Google Cloud Console and download its JSON."
        )

    print(f"Client secrets: {secrets}")
    print(f"Token will be saved to: {token}")
    print("Add these Authorized redirect URIs on your OAuth client if using Web type:")
    print(f"  http://localhost:{args.port}/")
    print(f"  http://127.0.0.1:{args.port}/")
    print("A browser window will open for Google sign-in...")
    path = authorize_oauth(
        client_secrets=secrets,
        token_path=token,
        open_browser=not args.no_browser,
        port=args.port,
    )
    print(f"Authorized. Token saved: {path}")
    print("You can now run: python upload_generations_to_drive.py")


if __name__ == "__main__":
    main()
