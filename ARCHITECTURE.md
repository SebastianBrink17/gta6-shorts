# Architecture

## Flow

```
content/queue/*.json      one approved script per video (text, sources, footage references)
        |
        v
GitHub Actions: "Render short"                     (free cloud runner, PC can be off)
  1. validate script      shorts/script.py         approval, sources, rumour rule, length
  2. narration            shorts/tts.py            Piper voice, one WAV per line
  3. subtitles            shorts/subtitles.py      built from the script text + audio timing
  4. video                shorts/render.py         FFmpeg: 9:16 crop, segments, subtitles, mix
  5. quality check        shorts/qc.py             resolution, length, audio, file size
        |
        v
GitHub pre-release "REVIEW: <id>"                  you watch it on phone or PC
docs/data/videos.json  ->  docs/index.html         dashboard on GitHub Pages
        |
        v   (stage 3, not built)
YouTube upload -> statistics -> daily report
```

## Design decisions

- **Scripts are files in the repository.** Simple, reviewable, and every video has a paper
  trail of its sources. Whoever writes the script (you, Claude in chat, or later a free
  model in the cloud), the same validator and the same approval rule apply.
- **Subtitles come from the script, not from speech recognition.** Each line is voiced
  separately, so its exact start and end are known. No transcription errors, no extra model.
- **Piper for the voice.** Open source, runs on the free runner's CPU, no account, no API key,
  no usage limit. The default voice `en_US-ljspeech-high` is trained on the public-domain
  LJ Speech dataset. Other Piper voices have other licenses: read the voice's model card
  before switching, especially before monetising.
- **Footage is stored as GitHub release assets**, not in the repository, because git rejects
  files over 100 MB and large repositories get slow.
- **Standard library only.** The only Python dependency is the voice engine.
- **No publishing code exists yet.** Stage 1-2 cannot publish by accident.

## Free-tier limits to watch

| Service | Free allowance | Our use |
|---|---|---|
| GitHub Actions, public repo | Free on standard runners | A render should take a few minutes (to be measured in stage 2) |
| GitHub Actions, private repo | 2,000 minutes per month | Would also be enough, but GitHub Pages is not free for private repos |
| GitHub release assets | Up to 2 GB per file | Footage clips and review videos |
| YouTube Data API (stage 3) | 10,000 quota units per day; an upload costs about 1,600 | About 6 uploads per day at most |

## Things that cannot be fully automatic for free (and what we do instead)

1. **Claude Pro does not work inside the cloud pipeline.** The subscription covers the chat
   app, not API calls from GitHub. Options at zero cost:
   (a) write scripts in batches in a Claude chat and add them to `content/queue` (most
   reliable, best fact checking), or (b) stage 2: generate drafts in the cloud with a free
   model tier (GitHub Models or Google Gemini free tier), which arrive as `draft` and still
   need approval. Free models make factual mistakes, so approval stays human.
2. **Fact checking cannot be trusted to an automatic step.** The pipeline enforces that
   sources exist and that rumours are labelled, but a person must confirm the sources really
   say what the script says.
3. **YouTube API uploads from a new, unaudited API project are locked as private.**
   To publish publicly through the API, the Google Cloud project must pass YouTube's free
   API compliance audit, which takes time and can be refused. Until then: the pipeline
   renders the video and you upload it from the YouTube app (about one minute per video).
   The OAuth app must also be set to "In production", otherwise the login expires every 7 days.
4. **TikTok's Content Posting API** only posts privately until TikTok has audited the app.
   Same fallback: manual upload of the finished file.
5. **Footage selection.** The pipeline cannot watch your recordings and find the best moment.
   You (or the script author) name the clip and the start time.

## Platform rules that shape the project

- YouTube does not monetise "inauthentic" mass-produced content: templated videos with a
  synthetic voice produced at scale. Keeping your own footage, varied scripts, a low daily
  volume and human approval is what keeps this channel on the right side of that rule.
- Gameplay footage is Rockstar's material, used under their fan-video policy. Record it
  yourself, avoid in-game radio music (copyright claims), and avoid story spoilers in titles.
- No trailers, no other creators' videos, no music without a documented license
  (the validator requires a `license` field for music).
- Unconfirmed information must be flagged and spoken as unconfirmed (validator enforced).

## Stage plan

| Stage | Content | State |
|---|---|---|
| 1 Foundation | Structure, pipeline, voice, subtitles, FFmpeg, tests, docs, dashboard | Written, untested |
| 2 Testing | First cloud runs, fix what breaks, tune look and voice, real footage, measure render time, optional draft generation with a free model | Next |
| 3 Publishing | YouTube OAuth + upload with manual approval, statistics into the dashboard, daily report, TikTok if approved | Not started |
| 4 Full automation | Scheduled runs, automatic publish within what the platforms allow | Not started |

## Known weak points to check first in stage 2

- `piper-tts==1.2.0` installing cleanly on the runner and accepting the command-line flags used.
- The voice model download address.
- Subtitle size and position on a real phone screen.
- The centre crop of 16:9 gameplay: action near the screen edges is lost; use `focus` per line.
