"""
cloud-animation-studio :: pipelines/hindi_kahani_cloud.py
=========================================================
Hindi Kahaniyan  --  full-bleed 1920x1080 60 fps 2D moral stories.

Design rules encoded here (from the channel's hard-won lessons):
  * every background is one painted plate, so characters are composited inside
    the art - never a white rectangular cut-out pasted on top
  * dialogue is STRICTLY sequential: each line is rendered to its own file and
    concatenated with a short beat between speakers, so voices never overlap
  * two Hindi neural voices (hi-IN-MadhurNeural / hi-IN-SwaraNeural) with
    per-character rate/pitch, monsoon rain + bansuri Foley underneath
  * smooth Ken Burns pans on every act, word-synced Hindi captions

  python pipelines/hindi_kahani_cloud.py --item-id story_01_barish_paratha
  python pipelines/hindi_kahani_cloud.py --seconds 180
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import artgen
import common as C

CHANNEL = "HINDI_KAHANI"
GAP = 0.34          # seconds of silence between sequential dialogue lines
LEAD_IN = 1.1
TAIL = 1.6

MOOD_BY_ACT = ["dusk", "day", "storm", "warm", "dawn"]


# --------------------------------------------------------------------------- #
# script assembly
# --------------------------------------------------------------------------- #
def build_script(item: dict) -> list[dict]:
    """Sequential dialogue lines: [{act, speaker, voice_key, text}]."""
    if item.get("script"):
        lines = []
        for i, ln in enumerate(item["script"]):
            lines.append({
                "act": int(ln.get("act", min(5, 1 + i * 5 // max(1, len(item["script"]))))),
                "speaker": ln.get("speaker") or ln.get("character", "Narrator"),
                "voice_key": ln.get("voice_key", "narrator"),
                "text": ln["text"].strip(),
            })
        return lines

    acts = item.get("acts", {})
    lines = []
    order = [k for k in sorted(acts.keys()) if k.startswith("act_")]
    for i, key in enumerate(order):
        text = str(acts[key]).strip()
        if text:
            lines.append({"act": i + 1, "speaker": "Narrator", "voice_key": "narrator", "text": text})
    if not lines:
        raise SystemExit("queue item has neither 'script' nor 'acts'")
    return lines


def render_lines(lines: list[dict], voices: dict, work: Path) -> tuple[Path, list[dict]]:
    """TTS each line with its own voice, then concatenate with fixed gaps."""
    parts: list[Path] = []
    spans: list[dict] = []
    cursor = LEAD_IN
    silence = work / "gap.wav"
    if not silence.exists():
        C.ffmpeg("-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={GAP}", str(silence))

    for idx, line in enumerate(lines):
        vcfg = voices.get(line["voice_key"], voices["narrator"])
        raw = work / f"line_{idx:02d}_raw.mp3"
        norm = work / f"line_{idx:02d}.wav"
        C.tts(line["text"], raw, **vcfg)
        C.normalize_voice(raw, norm)
        dur = C.media_duration(norm)
        spans.append({"index": idx, **line, "start": cursor, "end": cursor + dur, "duration": dur})
        parts.append(norm)
        cursor += dur
        if idx < len(lines) - 1:
            parts.append(silence)
            cursor += GAP

    total = cursor + TAIL
    concat_list = work / "voice_parts.txt"
    concat_list.write_text("".join(f"file '{p.as_posix()}'\n" for p in parts), encoding="utf-8")
    master = work / "voice_master.wav"
    C.ffmpeg("-f", "concat", "-safe", "0", "-i", str(concat_list),
             "-af", "loudnorm=I=-16:TP=-3:LRA=11,aresample=48000,apad=pad_dur=2",
             "-t", f"{total:.2f}", "-ac", "2", str(master))
    return master, spans


def word_timings_hindi(master: Path, spans: list[dict]) -> list[dict]:
    words = C.whisper_words(master, model_size=None)
    if words:
        return words
    C.log("whisper unavailable -> per-line proportional timings")
    out: list[dict] = []
    for span in spans:
        local = C.estimate_words(span["text"], span["duration"], lead_in=0.0, tail=0.0)
        for w in local:
            w["start"] += span["start"]
            w["end"] += span["start"]
        out.extend(local)
    return out


# --------------------------------------------------------------------------- #
# scenes
# --------------------------------------------------------------------------- #
ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"

CHAR_MAP = {
    "अर्जुन": "char_arjun.png",
    "arjun": "char_arjun.png",
    "धनीराम": "char_dhaniram.png",
    "dhaniram": "char_dhaniram.png",
    "बाबूराम": "char_baburam.png",
    "काका": "char_baburam.png",
    "baburam": "char_baburam.png",
    "मुखिया": "char_mukhiya_stpro.png",
    "mukhiya": "char_mukhiya_stpro.png",
    "विक्रम": "char_vikram_horror.png",
    "vikram": "char_vikram_horror.png",
    "भूत": "char_ghost_entity.png",
    "ghost": "char_ghost_entity.png",
}


def find_characters_for_act(speakers: list[str], act: int) -> list[Path]:
    """Find character sprite PNGs corresponding to speakers in this act."""
    chars_dir = ASSETS_DIR / "characters"
    found = []
    seen = set()
    for sp in speakers:
        sp_lower = sp.lower()
        for k, fname in CHAR_MAP.items():
            if k in sp_lower and fname not in seen:
                p = chars_dir / fname
                if p.exists():
                    found.append(p)
                    seen.add(fname)

    # Defaults per act if speaker was only Narrator
    if not found:
        if act == 1:
            for fn in ["char_dhaniram.png", "char_arjun.png"]:
                p = chars_dir / fn
                if p.exists() and fn not in seen:
                    found.append(p)
                    seen.add(fn)
        elif act in (2, 5):
            p = chars_dir / "char_arjun.png"
            if p.exists():
                found.append(p)
        elif act in (3, 4):
            for fn in ["char_baburam.png", "char_arjun.png"]:
                p = chars_dir / fn
                if p.exists() and fn not in seen:
                    found.append(p)
                    seen.add(fn)
    return found[:2]  # max 2 characters per scene


def find_background_for_act(item: dict, act: int, mood: str) -> Path | None:
    """Find high-quality painted background art plate."""
    bg_dir = ASSETS_DIR / "backgrounds"
    rain = bool(item.get("rain_acts") and act in item["rain_acts"]) or mood == "storm"
    if rain and (bg_dir / "bg_rainy_street.jpg").exists():
        return bg_dir / "bg_rainy_street.jpg"
    if mood == "night" and (bg_dir / "bg_kali_haveli.jpg").exists():
        return bg_dir / "bg_kali_haveli.jpg"
    if (bg_dir / "stpro_real_stage_1080p.jpg").exists():
        return bg_dir / "stpro_real_stage_1080p.jpg"
    if (bg_dir / "stpro_bg_village.jpg").exists():
        return bg_dir / "stpro_bg_village.jpg"
    return None


def act_timeline(spans: list[dict], duration: float) -> list[tuple[int, float, float]]:
    """Merge sequential lines into 5 act windows covering the whole master."""
    acts = sorted({int(s["act"]) for s in spans}) or [1]
    bounds: dict[int, list[float]] = {}
    for s in spans:
        a = int(s["act"])
        lo, hi = bounds.get(a, (s["start"], s["end"]))
        bounds[a] = [min(lo, s["start"]), max(hi, s["end"])]

    timeline: list[tuple[int, float, float]] = []
    ordered = sorted(bounds)
    for i, a in enumerate(ordered):
        start = 0.0 if i == 0 else bounds[a][0] - GAP / 2
        end = duration if i == len(ordered) - 1 else bounds[a][1] + GAP / 2
        timeline.append((a, max(0.0, start), min(duration, end)))
    return timeline


def ken_burns(still: Path, dst: Path, seconds: float, w: int, h: int, fps: int, direction: int) -> Path:
    """Smooth slow push / pull + drift, always full-bleed."""
    frames = max(2, int(round(seconds * fps)))
    zoom_step = 0.10 / frames
    if direction % 2 == 0:
        z = f"min(1.02+{zoom_step:.8f}*on,1.16)"
    else:
        z = f"max(1.16-{zoom_step:.8f}*on,1.02)"
    x = f"iw/2-(iw/zoom/2)+{int(w * 0.012)}*sin(on/{frames}*PI)"
    y = f"ih/2-(ih/zoom/2)-{int(h * 0.010)}*sin(on/{frames}*PI)"
    graph = (
        f"scale={int(w * 1.2)}:-2:flags=lanczos,"
        f"zoompan=z='{z}':x='{x}':y='{y}':d=1:s={w}x{h}:fps={fps},"
        f"setsar=1,format=yuv420p"
    )
    C.ffmpeg("-loop", "1", "-framerate", str(fps), "-t", f"{seconds:.3f}", "-i", str(still),
             "-vf", graph, "-r", str(fps), "-an", *C.encode_args(20), str(dst))
    return dst


def build_plate(item: dict, act: int, duration: float, w: int, h: int, fps: int,
                work: Path, index: int, speakers: list[str]) -> Path:
    mood = item.get("moods", {}).get(f"act_{act}") or MOOD_BY_ACT[(act - 1) % len(MOOD_BY_ACT)]
    rain = bool(item.get("rain_acts") and act in item["rain_acts"]) or mood == "storm"
    dst = work / f"scene_{index}_act{act}.mp4"

    bg_path = find_background_for_act(item, act, mood)
    if not bg_path:
        bg_path = artgen.hindi_scene(work / f"scene_{index}_act{act}_bg.jpg", mood=mood, w=w, h=h,
                                     variant=act, rain=rain, lamps=act >= 3)

    chars = find_characters_for_act(speakers, act)

    # If characters are available, composite them with 60fps breathing animation
    if chars:
        inputs = ["-loop", "1", "-t", f"{duration:.3f}", "-i", str(bg_path)]
        for ch in chars:
            inputs.extend(["-loop", "1", "-t", f"{duration:.3f}", "-i", str(ch)])

        if len(chars) == 1:
            fc = (
                "[0:v]scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080[bg]; "
                "[1:v]scale=-1:750[char1]; "
                "[bg][char1]overlay=x='W-w-180':y='H-h+10+6*sin(2*PI*t/1.2)'[outv]"
            )
        else:
            fc = (
                "[0:v]scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080[bg]; "
                "[1:v]scale=-1:750[char1]; "
                "[2:v]scale=-1:750[char2]; "
                "[bg][char1]overlay=x=160:y='H-h+10+6*cos(2*PI*t/1.3)'[s1]; "
                "[s1][char2]overlay=x='W-w-160':y='H-h+10+6*sin(2*PI*t/1.2)'[outv]"
            )

        cmd = inputs + [
            "-filter_complex", fc,
            "-map", "[outv]",
            "-r", str(fps),
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            "-an",
            *C.encode_args(20),
            str(dst)
        ]
        C.ffmpeg(*cmd)
        return dst

    # Fallback to pure Ken Burns background if no character sprite exists
    return ken_burns(bg_path, dst, duration, w, h, fps, direction=index)


# --------------------------------------------------------------------------- #
# captions
# --------------------------------------------------------------------------- #
def hindi_ass(dst: Path, item: dict, words: list[dict], w: int, h: int, duration: float) -> Path:
    st = C.STYLES["hindi_story"]
    title = item.get("title_hi") or ""
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Story,{st.font},{st.size},{st.primary},&H0067D9FF,{st.outline},&H80000000,-1,0,0,0,100,100,0.4,0,1,{st.outline_w},1,2,{st.margin_l},{st.margin_r},{st.margin_v},1
Style: Title,{st.font},86,&H00FFF3D6,&H0067D9FF,&H00120A06,&H00000000,-1,0,0,0,100,100,1,0,1,5,1,8,90,90,70,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    if title:
        lines.append(
            f"Dialogue: 3,{C._ass_time(0.3)},{C._ass_time(4.2)},Title,,0,0,0,,"
            f"{{\\fad(400,500)}}{title}"
        )
    for chunk in C.chunk_words(words, 5):
        if not chunk:
            continue
        start, end = chunk[0]["start"], chunk[-1]["end"]
        for i, act in enumerate(chunk):
            s = act["start"] if i else start
            e = chunk[i + 1]["start"] if i + 1 < len(chunk) else end + 0.2
            pieces = []
            for j, wd in enumerate(chunk):
                tok = wd["word"].replace("{", "(").replace("}", ")")
                if j == i:
                    pieces.append(f"{{\\c{st.active}\\fscx106\\fscy106}}{tok}{{\\c{st.primary}\\fscx100\\fscy100}}")
                else:
                    pieces.append(tok)
            lines.append(
                f"Dialogue: 2,{C._ass_time(s)},{C._ass_time(e)},Story,,0,0,0,,"
                f"{{\\fad(120,120)}}{' '.join(pieces)}"
            )
    dst.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")
    return dst


# --------------------------------------------------------------------------- #
# render
# --------------------------------------------------------------------------- #
def render(item: dict, out_override: str | None, keep_temp: bool) -> dict:
    cfg = C.channel_config(CHANNEL)
    w, h, fps = cfg["width"], cfg["height"], cfg["fps"]
    item_id = item["id"]
    work = C.CACHE_DIR / f"hindi_{item_id}"
    work.mkdir(parents=True, exist_ok=True)
    C.banner(f"HINDI_KAHANI :: {item.get('title_hi', item_id)} :: {w}x{h}@{fps}")

    lines = build_script(item)
    master, spans = render_lines(lines, cfg["voices"], work)
    duration = C.media_duration(master)
    C.log(f"voice master {duration:.2f}s across {len(lines)} sequential lines")
    (work / "timeline.json").write_text(
        json.dumps({"duration": duration, "lines": spans}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    timeline = act_timeline(spans, duration)
    plates = []
    for i, (act, start, end) in enumerate(timeline):
        act_lines = [s for s in spans if int(s["act"]) == act]
        speakers = [s["speaker"] for s in act_lines]
        plate = build_plate(item, act, end - start, w, h, fps, work, i, speakers)
        plates.append(plate)
        C.log(f"scene {i + 1}/{len(timeline)} act {act} {start:.2f}-{end:.2f}s speakers={speakers}")

    silent = C.concat_videos(plates, work / "plate.mp4", reencode=True)

    foley_kind = "rain" if any(int(s["act"]) in (item.get("rain_acts") or []) for s in spans) else "flute"
    foley = C.music_bed(cfg["music"]["kind"], work / "foley.wav", seconds=duration + 2,
                        gain_db=cfg["music"]["gain_db"])
    mix = C.mix_voice_music(master, foley, work / "mix.wav",
                            music_gain_db=cfg["music"]["gain_db"], duration=duration)

    words = word_timings_hindi(master, spans)
    ass = hindi_ass(work / "captions.ass", item, words, w, h, duration)

    final = Path(out_override) if out_override else (
        C.OUT_DIR / f"HINDI_{C.sanitize(item_id, 40)}_{time.strftime('%Y%m%d_%H%M')}.mp4"
    )
    ass_arg = str(ass).replace("\\", "/").replace(":", "\\:").replace("'", r"\'")
    C.ffmpeg(
        "-i", str(silent), "-i", str(mix),
        "-vf", f"ass='{ass_arg}'",
        *C.encode_args(19), *C.audio_args("192k"),
        "-t", f"{duration:.2f}", "-movflags", "+faststart", str(final),
    )

    title_hi = item.get("title_hi") or item.get("title_en") or item_id
    meta = {
        "channel": CHANNEL,
        "handle": cfg["handle"],
        "item_id": item_id,
        "title": f"{title_hi} | Hindi Kahani | Moral Story",
        "description": item.get("yt_description") or (
            f"{title_hi}\n\n{item.get('theme', '')}\n\n"
            "हर हफ़्ते नई कहानी — सब्सक्राइब करें।\n\n"
            "#HindiKahani #MoralStories #HindiCartoon #Kahaniyan"
        ),
        "tags": cfg["tags"] + [item.get("title_en", "")],
        "privacy": cfg["default_privacy"],
        "category_id": cfg["category_id"],
        "made_for_kids": cfg["made_for_kids"],
        "default_language": "hi",
        "default_audio_language": "hi",
        "video": str(final),
        "duration": C.media_duration(final),
        "width": w,
        "height": h,
        "fps": fps,
        "sha256": C.sha256_file(final),
        "scheduled_ist": item.get("scheduled_ist", "18:30"),
    }
    meta_path = final.with_suffix(".json")
    meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    C.log(f"rendered {final} ({meta['duration']:.2f}s)")

    if not keep_temp:
        for p in [master] + plates:
            Path(p).unlink(missing_ok=True)
    return meta


def main() -> int:
    ap = argparse.ArgumentParser(description="Hindi Kahani 2D cloud renderer")
    ap.add_argument("--item-id", default=None)
    ap.add_argument("--seconds", type=int, default=None, help="Target duration (optional)")
    ap.add_argument("--out", default=None)
    ap.add_argument("--keep-temp", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    cfg = C.channel_config(CHANNEL)
    item = C.pick_next_item(C.load_queue(cfg["queue"]), CHANNEL, args.item_id)
    if args.dry_run:
        C.log(json.dumps({"item": item, "lines": build_script(item)}, indent=2, ensure_ascii=False))
        return 0

    meta = render(item, args.out, args.keep_temp)
    print(json.dumps(meta, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
