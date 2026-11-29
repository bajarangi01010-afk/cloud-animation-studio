"""
cloud-animation-studio :: run_all.py
===================================
One entry point for both clouds.

  python run_all.py --channel BREATHBODY          # render + upload (private)
  python run_all.py --channel GTA6 --no-upload    # render only
  python run_all.py --channel HINDI_KAHANI --publish-at "2026-12-01 06:00"
  python run_all.py --channel ALL --dry-run       # show the plan

Renders with the channel pipeline, then hands the newest MP4 and its sidecar
JSON to the uploader. Every upload is private (or scheduled in IST) by design.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "pipelines"))

import common as C  # noqa: E402

PIPELINE_CMD = {
    "BREATHBODY": [sys.executable, "pipelines/breathbody_cloud.py"],
    "GTA6": [sys.executable, "pipelines/gta6_cloud.py"],
    "HINDI_KAHANI": [sys.executable, "pipelines/hindi_kahani_cloud.py"],
}


def render(channel: str, extra: list[str]) -> Path | None:
    before = set(C.OUT_DIR.glob("*.mp4"))
    cmd = PIPELINE_CMD[channel] + extra
    C.log(f"render: {' '.join(cmd)}")
    proc = subprocess.run(cmd, cwd=ROOT)
    if proc.returncode != 0:
        raise SystemExit(f"pipeline failed for {channel} (exit {proc.returncode})")
    new = sorted(set(C.OUT_DIR.glob("*.mp4")) - before, key=lambda p: p.stat().st_mtime)
    if not new:
        found = sorted(C.OUT_DIR.glob(f"{channel.split('_')[0]}*.mp4"), key=lambda p: p.stat().st_mtime)
        if found:
            return found[-1]
    return new[-1] if new else None


def upload(channel: str, video: Path, publish_at: str | None, dry_run: bool) -> int:
    cmd = [sys.executable, "uploader/youtube_cloud_upload.py",
           "--channel", channel, "--video", str(video)]
    meta = video.with_suffix(".json")
    if meta.exists():
        cmd += ["--meta", str(meta)]
    if publish_at:
        cmd += ["--publish-at", publish_at]
    if dry_run:
        cmd.append("--dry-run")
    C.log(f"upload: {' '.join(cmd)}")
    return subprocess.run(cmd, cwd=ROOT).returncode


def main() -> int:
    ap = argparse.ArgumentParser(description="Render (and privately upload) one channel in the cloud")
    ap.add_argument("--channel", required=True,
                    help="BREATHBODY | GTA6 | HINDI_KAHANI | ALL")
    ap.add_argument("--item-id", default=None)
    ap.add_argument("--seconds", type=int, default=None)
    ap.add_argument("--publish-at", default=None, help="IST 'YYYY-MM-DD HH:MM' schedule slot")
    ap.add_argument("--no-upload", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    channels = list(PIPELINE_CMD) if args.channel.upper() == "ALL" else [args.channel.upper()]
    for ch in channels:
        if ch not in PIPELINE_CMD:
            raise SystemExit(f"unknown channel {ch}")

    C.banner(f"cloud run :: {', '.join(channels)}"
             + (" [DRY RUN]" if args.dry_run else ""))
    C.log(f"encoder: {C.video_encoder()}  |  out dir: {C.OUT_DIR}")

    failures = 0
    for ch in channels:
        extra = []
        if args.item_id and len(channels) == 1:
            extra += ["--item-id", args.item_id]
        if args.seconds:
            extra += ["--seconds", str(args.seconds)]

        if args.dry_run:
            before = set(C.OUT_DIR.glob("*.mp4"))
            subprocess.run(PIPELINE_CMD[ch] + extra + ["--dry-run"], cwd=ROOT)
            continue

        try:
            video = render(ch, extra)
        except SystemExit as exc:
            C.log(f"FAILED {ch}: {exc}")
            failures += 1
            continue
        if not video:
            C.log(f"FAILED {ch}: pipeline produced no mp4")
            failures += 1
            continue
        C.log(f"{ch} -> {video}")

        if args.no_upload:
            continue
        code = upload(ch, video, args.publish_at, args.dry_run)
        if code != 0:
            failures += 1

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
