"""
cloud-animation-studio :: uploader/youtube_cloud_upload.py
=========================================================
Multi-channel YouTube Data API v3 uploader for cloud runners.

Credential sources, in priority order:
  1. environment JSON   YOUTUBE_CLIENT_SECRETS_<CHANNEL> / YOUTUBE_TOKEN_JSON_<CHANNEL>
                        and the generic YOUTUBE_CLIENT_SECRETS / YOUTUBE_TOKEN_JSON
  2. environment paths  ..._PATH pointing at a JSON file
  3. Google Drive dir   STUDIO_DRIVE_SECRETS (default
                        /content/drive/MyDrive/AutoYouTubeStudio/secrets)
                        with <channel>/client_secrets.json + token.json, or
                        channel-less client_secrets.json / token.json

Hard guardrails (never violated, even if a caller asks):
  * privacyStatus is forced to "private" unless an explicit IST publishAt is
    supplied, in which case the video is uploaded private and scheduled
  * SHA-256 duplicate prevention per channel (uploader/history/*.json)
  * OAuth refresh_token is used; no interactive browser flow in the cloud

  python uploader/youtube_cloud_upload.py --channel BREATHBODY \
      --video out/BREATHBODY_x.mp4 --publish-at "2026-12-01 06:00"
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipelines"))

import common as C  # noqa: E402

SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube"]
IST = timezone(timedelta(hours=5, minutes=30))
DRIVE_SECRETS = Path(os.environ.get(
    "STUDIO_DRIVE_SECRETS", "/content/drive/MyDrive/AutoYouTubeStudio/secrets"))


# --------------------------------------------------------------------------- #
# credentials
# --------------------------------------------------------------------------- #
def _parse_json_value(raw: str, what: str) -> dict:
    raw = raw.strip()
    if not raw:
        raise ValueError(f"empty {what}")
    if raw.startswith("{"):
        return json.loads(raw)
    p = Path(raw)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    raise ValueError(f"{what} is neither JSON nor an existing path")


def _read_channel_files(channel: str) -> tuple[dict | None, dict | None]:
    """Look for <drive>/<channel lower>/ then <drive>/ flat."""
    for folder in (DRIVE_SECRETS / channel.lower(), DRIVE_SECRETS, ROOT / "secrets" / channel.lower(), ROOT / "secrets"):
        cs = folder / "client_secrets.json"
        tk = folder / "token.json"
        if cs.exists():
            token = json.loads(tk.read_text(encoding="utf-8")) if tk.exists() else None
            return json.loads(cs.read_text(encoding="utf-8")), token
    return None, None


def load_credentials(channel: str) -> tuple[dict, dict]:
    ch = channel.upper()
    client_json = os.environ.get(f"YOUTUBE_CLIENT_SECRETS_{ch}") or os.environ.get("YOUTUBE_CLIENT_SECRETS", "")
    token_json = os.environ.get(f"YOUTUBE_TOKEN_JSON_{ch}") or os.environ.get("YOUTUBE_TOKEN_JSON", "")

    client_path = os.environ.get(f"YOUTUBE_CLIENT_SECRETS_PATH_{ch}") or os.environ.get("YOUTUBE_CLIENT_SECRETS_PATH", "")
    token_path = os.environ.get(f"YOUTUBE_TOKEN_PATH_{ch}") or os.environ.get("YOUTUBE_TOKEN_PATH", "")
    if not client_json and client_path:
        client_json = client_path
    if not token_json and token_path:
        token_json = token_path

    client: dict | None = None
    token: dict | None = None
    if client_json:
        client = _parse_json_value(client_json, "client secrets")
    if token_json:
        token = _parse_json_value(token_json, "token")

    if client is None or token is None:
        f_client, f_token = _read_channel_files(ch)
        client = client or f_client
        token = token or f_token

    if client is None:
        raise SystemExit(
            f"No OAuth client for {ch}. Set YOUTUBE_CLIENT_SECRETS_{ch} (JSON or path), "
            f"or place client_secrets.json in {DRIVE_SECRETS / ch.lower()}/"
        )
    if token is None:
        raise SystemExit(
            f"No OAuth token for {ch}. Cloud uploads need a refresh token: run "
            "`python uploader/youtube_cloud_upload.py --channel "
            f"{ch} --authorize` once on a machine with a browser, then store the "
            "printed JSON as the YOUTUBE_TOKEN_JSON secret."
        )
    return client, token


def build_service(channel: str):
    """Refresh the stored token and return an authenticated YouTube client."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    client, token = load_credentials(channel)
    # normalise installed-app client info into a token if only client exists
    if "installed" not in client and "web" not in client:
        raise SystemExit("client_secrets.json is not a Google OAuth client file")

    creds = Credentials.from_authorized_user_info(token, SCOPES)
    if not creds.valid:
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            C.log("refreshed OAuth access token")
        else:
            raise SystemExit("stored token has no refresh_token; re-run --authorize")
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def authorize(channel: str) -> int:
    """One-time local helper: prints a token JSON to paste into GitHub Secrets."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    client, _ = load_credentials(channel)
    flow = InstalledAppFlow.from_client_config(client, SCOPES)
    creds = flow.run_local_server(port=0, prompt="consent",
                                  authorization_prompt_message="Authorize {url}")
    print("\n--- copy the JSON below into YOUTUBE_TOKEN_JSON_%s ---" % channel.upper())
    print(creds.to_json())
    print("----------------------------------------------------------")
    return 0


# --------------------------------------------------------------------------- #
# upload
# --------------------------------------------------------------------------- #
def next_slot_ist(when: str | None) -> str | None:
    """Return RFC3339 UTC publishAt for an IST wall-clock string or window."""
    if not when:
        return None
    when = when.strip()
    if when.lower() in ("now", "false", "off"):
        return None
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(when, fmt).replace(tzinfo=IST)
            return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.0Z")
        except ValueError:
            continue
    raise SystemExit(f"unrecognised IST time {when!r}; use 'YYYY-MM-DD HH:MM'")


def upload(channel: str, video: Path, meta: dict, publish_at: str | None,
           dry_run: bool = False) -> dict:
    from googleapiclient.http import MediaFileUpload

    ch = channel.upper()
    cfg = C.channel_config(ch)
    digest = C.sha256_file(video)

    if C.already_uploaded(ch, digest):
        C.log(f"duplicate prevented: {digest[:12]} already in {ch} history")
        return {"status": "duplicate", "sha256": digest}

    privacy = str(meta.get("privacy") or cfg["default_privacy"]).lower()
    if privacy not in ("private", "unlisted", "scheduled"):
        C.log(f"SAFETY: privacy {privacy!r} refused -> private")
        privacy = "private"
    publish_utc = next_slot_ist(publish_at) if publish_at else None

    body = {
        "snippet": {
            "title": (meta.get("title") or video.stem)[:100],
            "description": (meta.get("description") or "")[:4900],
            "tags": [str(t) for t in (meta.get("tags") or [])][:40],
            "categoryId": str(meta.get("category_id") or cfg.get("category_id") or "22"),
            "defaultLanguage": meta.get("default_language") or "en",
            "defaultAudioLanguage": meta.get("default_audio_language") or meta.get("default_language") or "en",
        },
        "status": {
            "privacyStatus": "private",
            "selfDeclaredMadeForKids": bool(meta.get("made_for_kids", cfg.get("made_for_kids", False))),
            "embeddable": True,
        },
    }
    if publish_utc:
        body["status"]["publishAt"] = publish_utc
        C.log(f"scheduled for {publish_at} IST ({publish_utc})")

    C.log(f"uploading {video.name} -> {cfg['handle']} as {privacy}"
          + (" [DRY RUN]" if dry_run else ""))
    if dry_run:
        print(json.dumps(body, indent=2, ensure_ascii=False))
        return {"status": "dry_run", "body": body, "sha256": digest}

    service = build_service(ch)
    media = MediaFileUpload(str(video), mimetype="video/mp4", resumable=True, chunksize=8 * 1024 * 1024)
    request = service.videos().insert(part="snippet,status", body=body, media_body=media)

    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            C.log(f"  {int(status.progress() * 100)}% uploaded")

    video_id = response["id"]
    result = {
        "status": "uploaded",
        "channel": ch,
        "video_id": video_id,
        "url": f"https://youtu.be/{video_id}",
        "privacy": response.get("status", {}).get("privacyStatus", "private"),
        "publish_at": publish_utc,
        "sha256": digest,
        "item_id": meta.get("item_id"),
        "title": body["snippet"]["title"],
        "uploaded_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    C.record_upload(ch, digest, {
        "item_id": meta.get("item_id"),
        "video_id": video_id,
        "title": body["snippet"]["title"],
        "privacy": result["privacy"],
        "publish_at": publish_utc,
        "uploaded_utc": result["uploaded_utc"],
    })
    C.log(f"uploaded https://youtu.be/{video_id} ({result['privacy']})")
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description="Cloud YouTube uploader (private by default)")
    ap.add_argument("--channel", required=True, help="BREATHBODY | GTA6 | HINDI_KAHANI")
    ap.add_argument("--video", help="rendered mp4")
    ap.add_argument("--meta", help="sidecar JSON written by the pipeline (defaults to <video>.json)")
    ap.add_argument("--publish-at", default=None,
                    help="IST wall clock 'YYYY-MM-DD HH:MM'; omit to stay private")
    ap.add_argument("--authorize", action="store_true", help="one-time local OAuth helper")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    channel = args.channel.upper()
    if args.authorize:
        return authorize(channel)

    if not args.video:
        raise SystemExit("--video is required (or use --authorize)")

    video = Path(args.video)
    if not video.exists():
        raise SystemExit(f"video not found: {video}")
    meta_path = Path(args.meta) if args.meta else video.with_suffix(".json")
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}

    result = upload(channel, video, meta, args.publish_at, args.dry_run)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
