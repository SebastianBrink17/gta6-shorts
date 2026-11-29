# GTA 6 Shorts

Turns a short written script into a finished 1080x1920 YouTube Short in the cloud:
narration, burned-in subtitles, your own gameplay footage, automatic quality check.
Runs on GitHub Actions, so your PC can be off. Total cost: 0 DKK.

**Status: stage 1 prototype. The code has been written but has NOT been run yet.**
The first run on GitHub is the first real test. Nothing in this project publishes anything.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the design, the free-tier limits and the stage plan.

## What is built

| Part | State |
|---|---|
| Script format + validation (approval, sources, rumour rule, music permission) | Written, unit tests included, not yet run |
| Narration with Piper (free, open source, runs offline in the cloud) | Written, not yet run |
| Subtitles generated from the script text | Written, unit tests included, not yet run |
| FFmpeg rendering (vertical crop, segments, subtitles, loudness, optional music) | Written, not yet run |
| Quality check (resolution, length, audio present and audible, file size) | Written, not yet run |
| GitHub Actions workflow (manual start, review release) | Written, not yet run |
| Dashboard (PC + mobile) | Written, shows empty data until videos exist |
| Topic finding, automatic script writing | Not built (stage 2, see ARCHITECTURE.md) |
| YouTube upload, statistics, daily reports | Not built (stage 3) |
| TikTok upload | Not built (stage 3, needs TikTok approval) |

## Setup (about 10 minutes, all free)

1. Create a free GitHub account and a new **public** repository, for example `gta6-shorts`.
   Public matters: it gives unlimited free Actions minutes and a free dashboard page.
   Do not put passwords or keys in files; later stages use GitHub Secrets.
2. Upload everything in this folder to the repository, keeping the folder structure
   (on github.com: *Add file → Upload files*, then drag the folder contents in,
   including the `.github` folder).
3. Open the **Actions** tab. The *Tests* workflow starts by itself. It should turn green.
4. First test render, silent: *Actions → Render short → Run workflow*, choose `tts: dummy`.
   This tests FFmpeg, subtitles and the quality check without the voice.
5. Second test render with `tts: piper`. This tests the voice.
   Note: after step 4 the example script has moved to `content/done`. Move it back to
   `content/queue` (or add a new script) before running again.
6. Each successful render appears under **Releases** as `REVIEW: <id>`. Open it on your
   phone or PC and watch the video.
7. Dashboard: *Settings → Pages → Deploy from a branch → main, folder /docs*.
   The dashboard address is then `https://<your-user>.github.io/<repo>/`.

If a step fails, copy the red error text from the Actions log and send it to Claude.

## Writing a script

One JSON file per video in `content/queue/`. Example: `content/queue/001-leonida-map-regions.json`.

```json
{
  "id": "002-short-name",
  "title": "Title shown on YouTube (max 100 characters)",
  "description": "Description text.\n\n#gta6",
  "tags": ["gta 6"],
  "status": "approved",
  "rumour": false,
  "sources": ["https://www.rockstargames.com/VI"],
  "music": null,
  "lines": [
    { "text": "The hook. First line, max 14 words.", "clip": "pipework.mp4", "start": 12.5, "focus": 0.5 },
    { "text": "One sentence per line." }
  ]
}
```

- `status`: only `approved` scripts are rendered. Use `draft` while writing.
- `sources`: at least one link that backs up the facts. Required.
- `rumour`: must be `true` if the text mentions a leak or rumour, and then the narration
  itself must say it is unconfirmed. The validator enforces both directions.
- `clip`, `start`, `focus` (optional, per line): which footage file to show, where in the file
  to start (seconds), and where to crop horizontally (0 = left, 0.5 = centre, 1 = right).
  A line without `clip` gets a plain dark background, which is only good enough for testing.
- Game sound: when a line has a `clip`, the clip's own sound plays quietly under the voice
  (25 % volume; change with `"game_volume"` under `"audio"` in `config.json`).
- Scene lines: `{ "scene": 12, "clip": "file.mp4", "start": 95 }` plays 12 seconds of the
  clip with its original sound at full volume, with no voice and no subtitles. Use it for
  dialogue and moments that speak for themselves. Maximum 40 seconds per scene.
- `music`: `null`, or `{ "file": "track.mp3", "license": "link or text proving permission" }`.

## Adding your gameplay footage

Use only footage you recorded yourself. Cut short clips (10-60 seconds each, 1080p is plenty)
and upload them as files to a GitHub release with the tag **`clips`**
(*Releases → Draft a new release → tag: clips → attach files*). Each file can be up to 2 GB.
The workflow downloads them before rendering. Refer to them by file name in the script.

## Statistics and the daily report

The *Daily statistics* workflow runs every morning (and can be started by hand). It reads
public numbers from YouTube with a read-only API key stored as the GitHub secret
`YT_API_KEY`, and updates the dashboard.

A rendered short counts as published when a video **with the same title** appears on the
channel, so upload the short with the title from its review release. If you change the
title on YouTube, set `youtube_id` for that video by hand in `docs/data/videos.json`.

## Running on your own PC (optional)

Needs Python 3.11 and FFmpeg.

```
python -m unittest discover -s tests -v
python -m shorts.pipeline validate
python -m shorts.pipeline render --tts dummy
```
