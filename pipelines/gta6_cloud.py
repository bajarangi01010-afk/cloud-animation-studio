"""
cloud-animation-studio :: pipelines/gta6_cloud.py
=================================================
@GTA6ClipsDaily-q1w  --  1080x1920 60 fps Vice City neon Shorts.

Two modes, both fully in the cloud:
  * ORIGINAL  : synthesised neon backdrop (sun, palms, skyline, scrolling grid)
                + energetic commentator voiceover + word-synced pop captions.
  * CLIP      : yt-dlp downloads just the requested VOD/stream section, then
                reframes it to 9:16 over a blurred fill and burns captions.

  python pipelines/gta6_cloud.py --seconds 45
  python pipelines/gta6_cloud.py --item-id gta6_trailer_breakdown
  python pipelines/gta6_cloud.py --source-url "https://youtu.be/XXXX" --start 00:12:30 --end 00:13:05
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import artgen
import common as C

CHANNEL = "GTA6"


# --------------------------------------------------------------------------- #
# synthesised synthwave bed (numpy -> wav, a few ms instead of hundreds of lavfi)
# --------------------------------------------------------------------------- #
def _write_wav(path: Path, stereo: np.ndarray, sr: int = 48000) -> Path:
    data = np.clip(stereo, -1.0, 1.0)
    pcm = (data * 32767.0).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return path


def synthwave_bed(dst: Path, seconds: float, bpm: float = 104.0, gain_db: float = -22.0) -> Path:
    sr = 48000
    n = int(seconds * sr)
    t = np.arange(n, dtype=np.float32) / sr
    beat = 60.0 / bpm
    out = np.zeros(n, dtype=np.float32)

    def add_tone(freq: float, start: float, dur: float, amp: float, kind: str = "saw") -> None:
        i0 = int(start * sr)
        i1 = min(n, i0 + int(dur * sr))
        if i1 <= i0:
            return
        tt = np.arange(i1 - i0, dtype=np.float32) / sr
        env = np.sin(np.pi * np.minimum(1.0, tt / max(1e-3, dur))) ** 0.7
        if kind == "saw":
            sig = (2.0 * ((tt * freq) % 1.0) - 1.0) * 0.6 + np.sin(2 * np.pi * freq * tt) * 0.4
        else:
            sig = np.sin(2 * np.pi * freq * tt)
        out[i0:i1] += (sig * env * amp).astype(np.float32)

    bass = [55.0, 55.0, 65.41, 49.0]
    arp = [220.0, 261.63, 329.63, 392.0, 493.88, 392.0, 329.63, 261.63]
    steps = int(seconds / beat) + 1
    for s in range(steps):
        add_tone(bass[s % len(bass)], s * beat, beat * 0.92, 0.34, "saw")
    half = beat / 2
    for s in range(int(seconds / half) + 1):
        add_tone(arp[s % len(arp)], s * half, half * 0.85, 0.13, "sine")
    # pad: three detuned sines over the whole bed
    for f, a in ((110.0, 0.07), (164.81, 0.05), (220.0, 0.035)):
        out += (np.sin(2 * np.pi * f * t + 0.3 * np.sin(2 * np.pi * 0.12 * t)) * a).astype(np.float32)

    # simple kick for energy
    kstep = int(beat * sr)
    kick = (np.sin(2 * np.pi * 62 * np.arange(int(0.16 * sr)) / sr) *
            np.exp(-np.arange(int(0.16 * sr)) / (0.03 * sr))).astype(np.float32)
    for i in range(0, n - len(kick), kstep * 2):
        out[i:i + len(kick)] += kick * 0.30

    # gentle lowpass + fades + gain
    kernel = np.ones(24, dtype=np.float32) / 24.0
    out = np.convolve(out, kernel, mode="same").astype(np.float32)
    fade = int(1.5 * sr)
    out[:fade] *= np.linspace(0, 1, fade, dtype=np.float32)
    tail = min(n, int(3.0 * sr))
    out[-tail:] *= np.linspace(1, 0, tail, dtype=np.float32)
    out *= 10 ** (gain_db / 20.0) * 1.9

    stereo = np.stack([out, np.roll(out, 240)], axis=1)
    return _write_wav(dst, stereo, sr)


# --------------------------------------------------------------------------- #
# narration
# --------------------------------------------------------------------------- #
def narration_text(item: dict) -> str:
    hook = item.get("hook", "").strip()
    beats = [b.strip() for b in item.get("beats", []) if b.strip()]
    outro = item.get("outro", "Follow for daily GTA 6 news before it hits the feed.").strip()
    return " ".join(x for x in [hook, *beats, outro] if x)


def hud_ass(dst: Path, item: dict, words: list[dict], duration: float, w: int, h: int) -> Path:
    st = C.STYLES["neon_pop"]
    title = (item.get("hud_title") or "GTA 6 // VICE CITY INTEL").upper()
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Hud,{st.font},44,&H00FF4FD8,&H000000FF,&H00051018,&H00000000,-1,0,0,0,100,100,3,0,1,3,0,7,54,54,60,1
Style: Pop,{st.font},{st.size},&H00FFFFFF,&H00FF3BE0,&H00051018,&H60000000,-1,0,0,0,100,100,1,0,1,7,2,2,70,70,{st.margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [
        f"Dialogue: 3,{C._ass_time(0)},{C._ass_time(duration)},Hud,,0,0,0,,{{\\fad(250,250)}}{title}  //  DAILY",
    ]
    for chunk in C.chunk_words(words, 3):
        if not chunk:
            continue
        start, end = chunk[0]["start"], chunk[-1]["end"]
        for i, act in enumerate(chunk):
            s = act["start"] if i else start
            e = chunk[i + 1]["start"] if i + 1 < len(chunk) else end + 0.12
            pieces = []
            for j, wd in enumerate(chunk):
                tok = wd["word"].upper().replace("{", "(").replace("}", ")")
                if j == i:
                    pieces.append(f"{{\\c{st.active}\\fscx112\\fscy112}}{tok}{{\\c{st.primary}\\fscx100\\fscy100}}")
                else:
                    pieces.append(tok)
            lines.append(
                f"Dialogue: 2,{C._ass_time(s)},{C._ass_time(e)},Pop,,0,0,0,,"
                f"{{\\fad(60,60)\\pos({w // 2},{h - st.margin_v})}}{' '.join(pieces)}"
            )
    dst.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")
    return dst


# --------------------------------------------------------------------------- #
# video sources
# --------------------------------------------------------------------------- #
def download_clip(url: str, start: str, end: str, dst: Path) -> Path:
    section = f"*{start}-{end}"
    C.sh([
        "yt-dlp", "-f", "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080]/b",
        "--download-sections", section, "--force-keyframes-at-cuts",
        "--no-playlist", "--merge-output-format", "mp4",
        "-o", str(dst), url,
    ], check=True)
    if not dst.exists():
        candidates = sorted(dst.parent.glob("clip_src*"))
        if not candidates:
            raise RuntimeError("yt-dlp produced no file")
        return candidates[0]
    return dst


def reframe_vertical(src: Path, dst: Path, w: int, h: int, fps: int, seconds: float) -> Path:
    """Blurred fill + centred 16:9 source, no black bars, no letterbox boxes."""
    graph = (
        f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
        f"boxblur=28:2,eq=brightness=-0.12:saturation=1.25[bg];"
        f"[0:v]scale={w}:-2:flags=lanczos[fg];"
        f"[bg][fg]overlay=x=0:y=(H-h)/2,"
        f"fps={fps},trim=duration={seconds:.2f},setsar=1[v]"
    )
    C.ffmpeg("-i", str(src), "-filter_complex", graph, "-map", "[v]",
             "-an", "-r", str(fps), *C.encode_args(19), str(dst))
    return dst


def neon_plate(dst: Path, w: int, h: int, fps: int, seconds: float, variant: int) -> Path:
    bg = artgen.vice_city_background(dst.parent / f"vc_bg_{variant}.jpg", w, h, variant=variant)
    grid = artgen.neon_grid_overlay(dst.parent / "vc_grid.png", w, int(h * 0.38))

    frames = max(2, int(round(seconds * fps)))
    graph = (
        f"[0:v]scale={w}:{h},setsar=1,"
        f"zoompan=z='1.02+0.05*on/{frames}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
        f"d=1:s={w}x{h}:fps={fps}[bg];"
        f"[1:v]format=rgba,colorchannelmixer=aa=0.35,"
        f"crop=w={w}:h=ih:x=0:y='mod(t*90,ih)'[grid];"
        # subtle scanline sweep adds motion without a watermark
        f"[bg]drawbox=x=0:y='mod(t*260,{h})':w={w}:h=3:color=0xFF3BE0@0.10:t=fill[g];"
        f"[g][grid]overlay=x=0:y={int(h * 0.55)}:shortest=1,"
        f"fade=t=in:st=0:d=0.34,fade=t=out:st={max(0.5, seconds - 0.34)}:d=0.34,format=yuv420p[v]"
    )
    C.ffmpeg(
        "-loop", "1", "-framerate", str(fps), "-t", str(seconds), "-i", str(bg),
        "-loop", "1", "-framerate", str(fps), "-t", str(seconds), "-i", str(grid),
        "-filter_complex", graph, "-map", "[v]", "-r", str(fps),
        *C.encode_args(19), str(dst),
    )
    return dst


# --------------------------------------------------------------------------- #
# render
# --------------------------------------------------------------------------- #
def render(item: dict, seconds: int, out_override: str | None, source_url: str | None,
           start: str, end: str, keep_temp: bool) -> dict:
    cfg = C.channel_config(CHANNEL)
    w, h, fps = cfg["width"], cfg["height"], cfg["fps"]
    item_id = item.get("id", "clip")
    work = C.CACHE_DIR / f"gta6_{item_id}"
    work.mkdir(parents=True, exist_ok=True)
    C.banner(f"GTA6 :: {item.get('title', item_id)} :: {w}x{h}@{fps}")

    silent_src: Path | None = None
    if source_url:
        C.log("downloading VOD section with yt-dlp")
        raw_clip = download_clip(source_url, start, end, work / "clip_src.mp4")
        seconds = min(seconds, 60)
        silent_src = reframe_vertical(raw_clip, work / "reframed.mp4", w, h, fps, seconds)
        vo_text = item.get("clip_note") or (
            "This is the moment everyone is talking about. Watch the frame, then follow for daily GTA 6 intel."
        )
    else:
        variant = int(item.get("variant", 0))
        silent_src = neon_plate(work / "plate.mp4", w, h, fps, seconds, variant)
        vo_text = narration_text(item)

    raw = C.tts(vo_text, work / "vo_raw.wav", **cfg["voice"])
    vo = C.fit_audio(raw, work / "vo.wav", target_seconds=seconds)
    music = synthwave_bed(work / "music.wav", seconds + 2, gain_db=cfg["music"]["gain_db"])
    mix = C.mix_voice_music(vo, music, work / "mix.wav", music_gain_db=cfg["music"]["gain_db"],
                            duration=seconds)

    words = C.word_timings(vo, vo_text)
    if not words:
        words = C.estimate_words(vo_text, seconds)
    (work / "words.json").write_text(json.dumps(words, indent=2), encoding="utf-8")
    ass = hud_ass(work / "captions.ass", item, words, seconds, w, h)

    final = Path(out_override) if out_override else (
        C.OUT_DIR / f"GTA6_{C.sanitize(item_id, 40)}_{time.strftime('%Y%m%d_%H%M')}.mp4"
    )
    ass_arg = str(ass).replace("\\", "/").replace(":", "\\:").replace("'", r"\'")
    C.ffmpeg(
        "-i", str(silent_src), "-i", str(mix),
        "-vf", f"ass='{ass_arg}'",
        *C.encode_args(19), *C.audio_args("192k"),
        "-t", f"{seconds:.2f}", "-shortest", "-movflags", "+faststart", str(final),
    )

    title = item.get("yt_title") or item.get("title", "GTA 6 Intel")
    if len(title) > 95:
        title = title[:92].rstrip() + "..."
    meta = {
        "channel": CHANNEL,
        "handle": cfg["handle"],
        "item_id": item_id,
        "title": f"{title} #GTA6 #Shorts" if "#Shorts" not in title else title,
        "description": item.get("yt_description") or (
            f"{title}\n\n{vo_text}\n\n#GTA6 #GTA6News #ViceCity #Shorts"
        ),
        "tags": cfg["tags"] + item.get("tags", []),
        "privacy": cfg["default_privacy"],
        "category_id": cfg["category_id"],
        "made_for_kids": cfg["made_for_kids"],
        "video": str(final),
        "duration": C.media_duration(final),
        "width": w,
        "height": h,
        "fps": fps,
        "sha256": C.sha256_file(final),
        "source_url": source_url or "",
        "scheduled_ist": item.get("scheduled_ist", "18:30"),
    }
    meta_path = final.with_suffix(".json")
    meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    C.log(f"rendered {final} ({meta['duration']:.2f}s)")
    if not keep_temp:
        Path(raw).unlink(missing_ok=True)
    return meta


def main() -> int:
    ap = argparse.ArgumentParser(description="GTA6 Vice City 60fps vertical Shorts renderer")
    ap.add_argument("--item-id", default=None)
    ap.add_argument("--seconds", type=int, default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--source-url", default=None, help="yt-dlp supported URL for a VOD/stream clip")
    ap.add_argument("--start", default="00:00:00")
    ap.add_argument("--end", default="00:00:40")
    ap.add_argument("--keep-temp", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    cfg = C.channel_config(CHANNEL)
    item = C.pick_next_item(C.load_queue(cfg["queue"]), CHANNEL, args.item_id)
    seconds = args.seconds or int(item.get("seconds", cfg["duration_target"]))

    if args.dry_run:
        C.log(json.dumps({"item": item, "seconds": seconds}, indent=2, ensure_ascii=False))
        return 0

    meta = render(item, seconds, args.out, args.source_url, args.start, args.end, args.keep_temp)
    print(json.dumps(meta, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
