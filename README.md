# cloud-animation-studio

Three YouTube channels, rendered **entirely in the cloud** — Google Colab free T4 GPU or
GitHub Actions runners. The local laptop only edits Python/JSON and `git push`es.

| Channel | Pipeline | Output |
|---|---|---|
| `@Breathbody-n5o` | `pipelines/breathbody_cloud.py` | 1080×1920 @ 60 fps guided breathwork — glowing orb, 432 Hz pad, calm VO, word-synced captions |
| `@GTA6ClipsDaily-q1w` | `pipelines/gta6_cloud.py` | 1080×1920 @ 60 fps Vice City neon Shorts — synthwave bed, energetic VO, bold pop captions, optional `yt-dlp` VOD clipping |
| Hindi Kahaniyan | `pipelines/hindi_kahani_cloud.py` | 1920×1080 @ 60 fps 2D moral stories — painted full-bleed village scenes, sequential Hindi voices, rain/flute Foley, Ken Burns |

## Why this repo exists

Blender 5.3 + Remotion + Whisper on a `i5-1235U / 8 GB / Iris Xe` laptop pins the GPU at 100 %
and freezes the machine. Every heavy step therefore moved to cloud hardware:

* **Colab T4** → `h264_nvenc` encode, `faster-whisper large-v3` word timings.
* **GitHub Actions** → scheduled 06:00 / 18:00 IST runs, `libx264`, `faster-whisper base`.
* **Laptop** → code editing, previewing JSON, `git push`. Zero rendering.

## Layout

```
cloud-animation-studio/
├─ config/channels.json          single source of truth (sizes, voices, tags, privacy)
├─ pipelines/
│  ├─ common.py                  ffmpeg/encoder/TTS/whisper/captions/audio helpers
│  ├─ artgen.py                  PIL painted backdrops + alpha glows (no stickers)
│  ├─ breathbody_cloud.py        orb breathing video
│  ├─ gta6_cloud.py              neon vertical Shorts + VOD clipper
│  └─ hindi_kahani_cloud.py      painted 2D Kahani with sequential voices
├─ uploader/youtube_cloud_upload.py   multi-channel, private-by-default, SHA-256 dedupe
├─ queues/                       pre-loaded topic/story queues (JSON)
├─ colab/Cloud_GPU_Studio.ipynb  one-click T4 notebook (install → Drive → render)
├─ run_all.py                    one entry point: render + upload a channel
└─ .github/workflows/daily_autopilot.yml   24/7 scheduler
```

## Quick start (cloud only)

```bash
# 1. render + upload as private, in whatever cloud you're on
python run_all.py --channel BREATHBODY

# 2. render only (no upload)
python run_all.py --channel GTA6 --no-upload

# 3. schedule in IST instead of leaving it private
python run_all.py --channel HINDI_KAHANI --publish-at "2026-12-01 06:00"

# 4. clip a live VOD with yt-dlp, reframed to 9:16
python pipelines/gta6_cloud.py --source-url "https://youtu.be/XXXX" --start 00:12:30 --end 00:13:05

# 5. see what would be produced, touching nothing
python run_all.py --channel ALL --dry-run
```

## Credentials (never committed)

`.gitignore` blocks `secrets/`, `*secret*.json`, `*token*.json` and every media file.
The uploader reads credentials from, in order:

1. `YOUTUBE_CLIENT_SECRETS_<CHANNEL>` / `YOUTUBE_TOKEN_JSON_<CHANNEL>` (JSON **or** a path)
2. `YOUTUBE_CLIENT_SECRETS` / `YOUTUBE_TOKEN_JSON`
3. `..._PATH` variants
4. Google Drive: `/content/drive/MyDrive/AutoYouTubeStudio/secrets/<channel>/client_secrets.json` + `token.json`, or the same files flat in `secrets/`

To mint a refresh token for a channel (once, on a machine with a browser):

```bash
python uploader/youtube_cloud_upload.py --channel BREATHBODY --authorize
```

Paste the printed JSON into GitHub → Settings → Secrets → Actions as
`YOUTUBE_TOKEN_JSON_BREATHBODY`, and the OAuth client as `YOUTUBE_CLIENT_SECRETS_BREATHBODY`.
Repeat with `GTA6` and `HINDI_KAHANI`.

## Known caveat: one Google login, one channel

The YouTube Data API uploads to the channel that owns the authenticated token. If two of your
channels are brand channels under the *same* Google account, a single token cannot choose which
one receives the video — the upload lands on the account's default channel. Give each channel its
own Google login and run `--authorize` once per login, storing a separate
`YOUTUBE_TOKEN_JSON_<CHANNEL>`. The uploader never guesses: it uses exactly the token for the
channel key you pass.

## Safety guarantees

* `privacyStatus` is **always** `private`; a request for `public` is refused and downgraded.
  The only automatic path to live is `--publish-at`, which is interpreted as **IST** and sent
  as UTC `publishAt`.
* SHA-256 of every rendered file is stored per channel in `uploader/history/`; a second upload
  of identical bytes is skipped before any network call.
* No local rendering, no local scheduled tasks, no rendered media in git.
