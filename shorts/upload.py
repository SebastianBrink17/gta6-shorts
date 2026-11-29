"""Upload a rendered short to YouTube as a private video scheduled for tomorrow morning.

    python -m shorts.upload --id 004-some-short

The video is uploaded private with a publish time of tomorrow at 06:00 Danish time.
Until then it is only visible to the channel owner in YouTube Studio, who can delete it
(it is never published) or leave it (it goes public at the scheduled time).

Environment (GitHub secrets):
    YT_CLIENT_ID, YT_CLIENT_SECRET   OAuth client from Google Cloud
    YT_REFRESH_TOKEN                 long-lived login for the channel
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import script

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "out"
DATA = ROOT / "docs" / "data" / "videos.json"
SCRIPT_FOLDERS = (ROOT / "content" / "done", ROOT / "content" / "queue")

TOKEN_URL = "https://oauth2.googleapis.com/token"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status"
GAMING_CATEGORY = "20"
TIMEZONE = "Europe/Copenhagen"
PUBLISH_HOUR = 6


# ---------- Pure logic (covered by tests) ----------

def publish_time(now: datetime, tz: str = TIMEZONE, hour: int = PUBLISH_HOUR) -> str:
    """Tomorrow at `hour` o'clock local time, as the UTC text YouTube expects."""
    local = now.astimezone(ZoneInfo(tz))
    target = (local + timedelta(days=1)).replace(hour=hour, minute=0, second=0, microsecond=0)
    return target.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_metadata(s: dict, publish_at: str) -> dict:
    return {
        "snippet": {
            "title": str(s["title"])[:100],
            "description": str(s.get("description", ""))[:4900],
            "tags": [str(t) for t in s.get("tags", [])][:15],
            "categoryId": GAMING_CATEGORY,
        },
        "status": {
            "privacyStatus": "private",
            "publishAt": publish_at,
            "selfDeclaredMadeForKids": False,
        },
    }


def mark_uploaded(data: dict, script_id: str, youtube_id: str, publish_at: str) -> bool:
    for video in data.get("videos", []):
        if video.get("id") == script_id:
            video["youtube_id"] = youtube_id
            video["status"] = "scheduled"
            video["publish_at"] = publish_at
            return True
    return False


# ---------- Network ----------

def _fail(what: str, exc: urllib.error.HTTPError):
    body = exc.read().decode("utf-8", "replace")[:800]
    raise SystemExit(f"{what} failed with HTTP {exc.code}: {body}")


def access_token(client_id: str, client_secret: str, refresh_token: str) -> str:
    form = urllib.parse.urlencode({
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }).encode("utf-8")
    try:
        with urllib.request.urlopen(urllib.request.Request(TOKEN_URL, data=form, method="POST"), timeout=30) as r:
            return json.load(r)["access_token"]
    except urllib.error.HTTPError as exc:
        _fail("Google login (refresh token)", exc)


def upload_video(path: Path, metadata: dict, token: str) -> str:
    size = path.stat().st_size
    start = urllib.request.Request(
        UPLOAD_URL, data=json.dumps(metadata).encode("utf-8"), method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Type": "video/mp4",
            "X-Upload-Content-Length": str(size),
        },
    )
    try:
        with urllib.request.urlopen(start, timeout=60) as r:
            location = r.headers.get("Location")
    except urllib.error.HTTPError as exc:
        _fail("Starting the upload", exc)
    if not location:
        raise SystemExit("YouTube did not return an upload address.")

    send = urllib.request.Request(
        location, data=path.read_bytes(), method="PUT",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "video/mp4", "Content-Length": str(size)},
    )
    try:
        with urllib.request.urlopen(send, timeout=900) as r:
            return json.load(r)["id"]
    except urllib.error.HTTPError as exc:
        _fail("Sending the video", exc)


# ---------- Entry point ----------

def find_script(script_id: str):
    for folder in SCRIPT_FOLDERS:
        for path in sorted(folder.glob("*.json")):
            try:
                s = script.load(path)
            except (ValueError, OSError):
                continue
            if s.get("id") == script_id:
                return s
    return None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="shorts.upload")
    parser.add_argument("--id", required=True, help="script id of a rendered video in out/")
    args = parser.parse_args(argv)

    secrets = {name: os.environ.get(name, "").strip()
               for name in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")}
    missing = [name for name, value in secrets.items() if not value]
    if missing:
        raise SystemExit("Missing GitHub secrets: " + ", ".join(missing))

    video = OUT / f"{args.id}.mp4"
    if not video.is_file():
        raise SystemExit(f"{video} not found. Render the video first.")
    s = find_script(args.id)
    if s is None:
        raise SystemExit(f"Script {args.id} not found in content/done or content/queue.")

    publish_at = publish_time(datetime.now(timezone.utc))
    token = access_token(secrets["YT_CLIENT_ID"], secrets["YT_CLIENT_SECRET"], secrets["YT_REFRESH_TOKEN"])
    youtube_id = upload_video(video, build_metadata(s, publish_at), token)

    if DATA.exists():
        data = json.loads(DATA.read_text(encoding="utf-8"))
        if mark_uploaded(data, args.id, youtube_id, publish_at):
            DATA.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    text = (f"Uploaded **{s['title']}** as a private video.\n\n"
            f"- Scheduled to go public: {publish_at} (06:00 Danish time tomorrow)\n"
            f"- Review it: https://studio.youtube.com/video/{youtube_id}/edit\n"
            f"- Delete it in YouTube Studio if you do not want it published.\n")
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write("## YouTube upload\n\n" + text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
