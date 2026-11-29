"""Collect public YouTube statistics for the dashboard and the daily report.

    python -m shorts.stats

Needs two environment variables:
    YT_API_KEY   a YouTube Data API v3 key (read-only, stored as a GitHub secret)
    YT_CHANNEL   the channel handle, for example @LosSantosLegends-GTA

What it does:
  1. Reads the channel's subscriber and view counts.
  2. Finds rendered shorts on the channel by title and marks them as published.
  3. Reads views, likes and comments for every published short.
  4. Writes everything to docs/data/videos.json, including a short daily report.

It only reads public data. It cannot upload, change or delete anything.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

API = "https://www.googleapis.com/youtube/v3/"
ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "docs" / "data" / "videos.json"


# ---------- YouTube API (network) ----------

def api_get(resource: str, key: str, **params) -> dict:
    params["key"] = key
    url = API + resource + "?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:500]
        raise SystemExit(f"YouTube API error {exc.code} on '{resource}': {body}")
    except urllib.error.URLError as exc:
        raise SystemExit(f"Could not reach the YouTube API: {exc.reason}")


def fetch_channel(handle: str, key: str) -> dict:
    data = api_get("channels", key, part="statistics,contentDetails", forHandle=handle)
    items = data.get("items") or []
    if not items:
        raise SystemExit(f"Channel '{handle}' was not found")
    channel = items[0]
    stats = channel.get("statistics", {})
    return {
        "subscribers": int(stats.get("subscriberCount", 0)),
        "views": int(stats.get("viewCount", 0)),
        "videos": int(stats.get("videoCount", 0)),
        "uploads": channel["contentDetails"]["relatedPlaylists"]["uploads"],
    }


def fetch_uploads(playlist: str, key: str, pages: int = 4) -> list[dict]:
    """The channel's most recent uploads, newest first (up to pages * 50)."""
    uploads: list[dict] = []
    token = None
    for _ in range(pages):
        params = {"part": "snippet,contentDetails", "playlistId": playlist, "maxResults": 50}
        if token:
            params["pageToken"] = token
        data = api_get("playlistItems", key, **params)
        for item in data.get("items", []):
            uploads.append({
                "id": item["contentDetails"]["videoId"],
                "title": item["snippet"]["title"],
                "published": item["contentDetails"].get("videoPublishedAt"),
            })
        token = data.get("nextPageToken")
        if not token:
            break
    return uploads


def fetch_stats(ids: list[str], key: str) -> dict:
    stats: dict = {}
    for i in range(0, len(ids), 50):
        data = api_get("videos", key, part="statistics", id=",".join(ids[i:i + 50]))
        for item in data.get("items", []):
            s = item.get("statistics", {})
            stats[item["id"]] = {
                "views": int(s.get("viewCount", 0)),
                "likes": int(s.get("likeCount", 0)),
                "comments": int(s.get("commentCount", 0)),
            }
    return stats


# ---------- Pure logic (covered by tests) ----------

def norm(title: str) -> str:
    """Compare titles by letters and digits only, so small punctuation changes still match."""
    return re.sub(r"[^a-z0-9]+", "", str(title).lower())


def match_uploads(videos: list[dict], uploads: list[dict]) -> int:
    """Mark rendered shorts as published when a video with the same title is on the channel."""
    by_title = {}
    for upload in reversed(uploads):  # uploads are newest first, so the newest wins
        by_title[norm(upload["title"])] = upload
    matched = 0
    for video in videos:
        if video.get("youtube_id"):
            continue
        upload = by_title.get(norm(video.get("title", "")))
        if upload:
            video["youtube_id"] = upload["id"]
            video["status"] = "published"
            video["published"] = upload.get("published")
            matched += 1
    return matched


def apply_stats(videos: list[dict], stats: dict, today: str) -> None:
    for video in videos:
        s = stats.get(video.get("youtube_id"))
        if not s:
            continue
        video.update(s)
        video["status"] = "published"  # public numbers exist, so the video is live
        history = [h for h in video.get("history", []) if h.get("date") != today]
        history.append({"date": today, "views": s["views"]})
        video["history"] = history[-60:]


def mark_not_public(videos: list[dict], stats: dict, now: datetime) -> None:
    """A scheduled upload that is still not public well after its publish time was either
    deleted by the owner or is held private by YouTube. Public data cannot tell which."""
    for video in videos:
        if video.get("status") != "scheduled" or video.get("youtube_id") in stats:
            continue
        try:
            due = datetime.strptime(str(video.get("publish_at", "")), "%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            continue
        if now - due.replace(tzinfo=timezone.utc) > timedelta(hours=12):
            video["status"] = "not public"


def add_channel_day(history: list[dict], channel: dict, today: str) -> list[dict]:
    history = [h for h in history if h.get("date") != today]
    history.append({
        "date": today,
        "subscribers": channel["subscribers"],
        "views": channel["views"],
        "videos": channel["videos"],
    })
    return history[-400:]


def build_report(data: dict, today: str) -> dict:
    lines: list[str] = []
    videos = data.get("videos", [])
    history = data.get("channel_history", [])

    if history:
        cur = history[-1]
        line = f"Channel: {cur['subscribers']} subscribers, {cur['views']} total views"
        if len(history) > 1:
            prev = history[-2]
            line += (f" ({cur['subscribers'] - prev['subscribers']:+d} subscribers, "
                     f"{cur['views'] - prev['views']:+d} views since {prev['date']})")
        lines.append(line)

    hidden = ("scheduled", "not public")
    published = [v for v in videos if v.get("youtube_id") and v.get("status") not in hidden]
    lines.append(f"Shorts: {len(videos)} created, {len(published)} published")

    for video in videos:
        if video.get("status") == "scheduled":
            lines.append(f"Scheduled: {video.get('title', video.get('id'))} "
                         f"(goes public {video.get('publish_at', 'soon')} unless you delete it)")
    gone = [str(v.get("title", v.get("id"))) for v in videos if v.get("status") == "not public"]
    if gone:
        lines.append("Not public after the publish time (deleted, or held private by YouTube): "
                     + "; ".join(gone))

    for video in sorted(published, key=lambda v: v.get("views", 0), reverse=True)[:5]:
        h = video.get("history", [])
        gain = f" ({h[-1]['views'] - h[-2]['views']:+d} since last report)" if len(h) > 1 else ""
        lines.append(f"{video.get('title', video.get('id'))}: {video.get('views', 0)} views, "
                     f"{video.get('likes', 0)} likes, {video.get('comments', 0)} comments{gain}")

    waiting = [str(v.get("title", v.get("id"))) for v in videos if not v.get("youtube_id")]
    if waiting:
        lines.append("Rendered but not found on YouTube yet: " + "; ".join(waiting))

    return {"date": today, "lines": lines}


# ---------- Entry point ----------

def main() -> int:
    key = os.environ.get("YT_API_KEY", "").strip()
    handle = os.environ.get("YT_CHANNEL", "").strip()
    if not key:
        raise SystemExit("YT_API_KEY is not set. Add it under Settings > Secrets and variables > Actions.")
    if not handle:
        raise SystemExit("YT_CHANNEL is not set (the channel handle, starting with @).")

    data = {"updated": None, "videos": [], "channel_history": []}
    if DATA.exists():
        data.update(json.loads(DATA.read_text(encoding="utf-8")))

    now = datetime.now(timezone.utc)
    today = now.strftime("%Y-%m-%d")

    channel = fetch_channel(handle, key)
    uploads = fetch_uploads(channel["uploads"], key)
    matched = match_uploads(data["videos"], uploads)
    ids = [v["youtube_id"] for v in data["videos"] if v.get("youtube_id")]
    found = fetch_stats(ids, key) if ids else {}
    apply_stats(data["videos"], found, today)
    mark_not_public(data["videos"], found, now)
    data["channel_history"] = add_channel_day(data.get("channel_history", []), channel, today)
    data["daily_report"] = build_report(data, today)
    data["updated"] = now.isoformat(timespec="seconds")

    DATA.parent.mkdir(parents=True, exist_ok=True)
    DATA.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    text = "\n".join(f"- {line}" for line in data["daily_report"]["lines"])
    print(f"Daily report {today} ({matched} newly matched)\n{text}")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(f"## Daily report {today}\n\n{text}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
