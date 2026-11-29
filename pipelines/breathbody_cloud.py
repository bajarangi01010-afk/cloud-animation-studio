"""
cloud-animation-studio :: pipelines/breathbody_cloud.py
======================================================
@Breathbody-n5o  --  silent, 60 fps, glowing guided-breathwork video.

Render target: cloud only (Colab T4 or GitHub Actions). A single 1080x1920
painted plate plus alpha-keyed orb/ring layers are animated in ffmpeg, so the
whole 60 s 60 fps master costs a few seconds of CPU/GPU instead of thousands of
Python frames.

  python pipelines/breathbody_cloud.py --seconds 60
  python pipelines/breathbody_cloud.py --item-id bb_478_calm --seconds 90
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import artgen
import common as C

CHANNEL = "BREATHBODY"


# --------------------------------------------------------------------------- #
# breathing programme
# --------------------------------------------------------------------------- #
def protocol_from_item(item: dict) -> dict:
    """4-7-8 / box / coherent breathing, all expressible as phase seconds."""
    return {
        "name": item.get("technique", "Box Breathing"),
        "phases": item.get("phases", [
            {"label": "Breathe In", "seconds": 4, "kind": "in"},
            {"label": "Hold", "seconds": 4, "kind": "hold"},
            {"label": "Breathe Out", "seconds": 4, "kind": "out"},
            {"label": "Hold", "seconds": 4, "kind": "hold"},
        ]),
    }


def build_narration(item: dict, proto: dict, cycles: int) -> str:
    intro = item.get("intro") or (
        f"Welcome. Let's begin {proto['name'].lower()}. "
        "Find a comfortable seat, soften your shoulders, and let your breath slow down."
    )
    cue = item.get("cue") or "Follow the glow: it expands as you inhale, and settles as you exhale."
    outro = item.get("outro") or (
        "Beautiful. Carry this calm with you. Open your eyes gently when you are ready."
    )
    return f"{intro} {cue} We will complete {cycles} rounds together. {outro}"


def cycle_math(proto: dict) -> tuple[float, list[tuple[float, float, dict]]]:
    phases = proto["phases"]
    total = sum(float(p["seconds"]) for p in phases)
    timeline, cursor = [], 0.0
    for p in phases:
        timeline.append((cursor, cursor + float(p["seconds"]), p))
        cursor += float(p["seconds"])
    return total, timeline


# --------------------------------------------------------------------------- #
# captions
# --------------------------------------------------------------------------- #
def breath_captions(dst: Path, proto: dict, cycle_len: float, lead_in: float,
                    duration: float, w: int, h: int, words: list[dict]) -> Path:
    st = C.STYLES["calm_soft"]
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cue,{st.font},64,&H00FFFFFF,&H00FFD9A0,&H00321E14,&H00000000,-1,0,0,0,100,100,1,0,1,3.2,0,5,40,40,0,1
Style: Word,{st.font},{st.size},{st.primary},{st.active},{st.outline},{st.back},-1,0,0,0,100,100,0.6,0,1,3.2,0,2,80,80,{st.margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines: list[str] = []
    _, timeline = cycle_math(proto)

    # phase cue in the centre of the orb
    idx = 0
    t = lead_in
    while t < duration - 0.5:
        for start, end, phase in timeline:
            s = t + start
            e = min(duration - 0.1, t + end)
            if s >= duration - 0.5:
                break
            label = phase["label"].upper()
            countdown = ""
            if phase["kind"] in ("in", "out"):
                steps = max(2, int(round(float(phase["seconds"]))))
                mid = s + (e - s) / 2
                countdown = f" {steps}" if e - s > 3 else ""
                label = f"{label}{countdown}"
            lines.append(
                f"Dialogue: 2,{C._ass_time(s)},{C._ass_time(e)},Cue,,0,0,0,,"
                f"{{\\fad(260,260)\\fs72}}{label}"
            )
        t += cycle_len
        idx += 1

    # narration: word-synced, but only in the safe band above the bottom edge
    for chunk in C.chunk_words(words, 4):
        if not chunk:
            continue
        start, end = chunk[0]["start"], chunk[-1]["end"]
        for i, act in enumerate(chunk):
            s = act["start"] if i else start
            e = chunk[i + 1]["start"] if i + 1 < len(chunk) else end + 0.16
            pieces = []
            for j, wd in enumerate(chunk):
                tok = wd["word"].replace("{", "(").replace("}", ")")
                if j == i:
                    pieces.append(f"{{\\c{st.active}\\fscx106\\fscy106}}{tok}{{\\c{st.primary}\\fscx100\\fscy100}}")
                else:
                    pieces.append(tok)
            lines.append(
                f"Dialogue: 1,{C._ass_time(s)},{C._ass_time(e)},Word,,0,0,0,,"
                f"{{\\fad(90,90)}}{' '.join(pieces)}"
            )

    dst.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")
    return dst


# --------------------------------------------------------------------------- #
# render
# --------------------------------------------------------------------------- #
def render(item: dict, seconds: int, out_override: str | None, keep_temp: bool) -> dict:
    cfg = C.channel_config(CHANNEL)
    w, h, fps = cfg["width"], cfg["height"], cfg["fps"]
    item_id = item["id"]
    work = C.CACHE_DIR / f"breathbody_{item_id}"
    work.mkdir(parents=True, exist_ok=True)

    proto = protocol_from_item(item)
    cycle_len, timeline = cycle_math(proto)
    cycles = max(3, int((seconds - 6) / cycle_len))

    C.banner(f"BREATHBODY :: {item.get('title', item_id)} :: {proto['name']} x{cycles}")

    # ---- art ------------------------------------------------------------- #
    bg = artgen.breathbody_background(work / "bg.jpg", w, h, mood=item.get("mood", "calm"))
    orb = artgen.orb_sprite(work / "orb.png", 900, tuple(item.get("tint", [168, 232, 255])))
    ring = artgen.ring_sprite(work / "ring.png", 1120, tuple(item.get("tint", [190, 240, 255])))

    # ---- narration ------------------------------------------------------- #
    narration = build_narration(item, proto, cycles)
    (work / "narration.txt").write_text(narration, encoding="utf-8")
    raw = C.tts(narration, work / "vo_raw.wav", **cfg["voice"])
    vo = C.fit_audio(raw, work / "vo.wav", target_seconds=seconds)

    # ---- music ----------------------------------------------------------- #
    music = C.music_bed(cfg["music"]["kind"], work / "music.wav",
                        seconds=seconds + 2, gain_db=cfg["music"]["gain_db"])
    mix = C.mix_voice_music(vo, music, work / "mix.wav", music_gain_db=cfg["music"]["gain_db"],
                            duration=seconds)

    # ---- word timings + captions ----------------------------------------- #
    words = C.word_timings(vo, narration)
    (work / "words.json").write_text(json.dumps(words, indent=2), encoding="utf-8")
    ass = breath_captions(work / "captions.ass", proto, cycle_len, lead_in=0.6,
                          duration=seconds, w=w, h=h, words=words)

    # ---- animated plate -------------------------------------------------- #
    # orb scale follows the exact breathing curve; the ring breathes slower.
    orb_size = int(min(w, h) * 0.78)
    amp = 0.12
    orb_scale = (
        f"{orb_size}*(1+{amp}*sin(2*PI*t/{cycle_len:.4f}-PI/2))"
    )
    ring_scale = (
        f"{int(orb_size * 1.22)}*(1+0.09*sin(2*PI*t/{cycle_len:.4f}-PI/2))"
    )
    graph = (
        f"[0:v]scale={w}:{h},setsar=1[bg];"
        f"[1:v]format=rgba,scale=w='{orb_scale}':h='{orb_scale}':eval=frame[orb];"
        f"[2:v]format=rgba,scale=w='{ring_scale}':h='{ring_scale}':eval=frame,"
        f"colorchannelmixer=aa=0.28[ring];"
        f"[bg][ring]overlay=x=(W-w)/2:y=(H-h)/2-{int(h * 0.06)}[b2];"
        f"[b2][orb]overlay=x=(W-w)/2:y=(H-h)/2-{int(h * 0.06)}:shortest=1,"
        f"fade=t=in:st=0:d=1.2,fade=t=out:st={max(1, seconds - 1.2)}:d=1.2,format=yuv420p[v]"
    )
    silent = work / "plate.mp4"
    C.ffmpeg(
        "-loop", "1", "-framerate", str(fps), "-t", str(seconds), "-i", str(bg),
        "-loop", "1", "-framerate", str(fps), "-t", str(seconds), "-i", str(orb),
        "-loop", "1", "-framerate", str(fps), "-t", str(seconds), "-i", str(ring),
        "-filter_complex", graph, "-map", "[v]",
        "-r", str(fps), *C.encode_args(19, preset="p5"), str(silent),
    )

    # ---- captions + audio ------------------------------------------------ #
    ass_arg = str(ass).replace("\\", "/").replace(":", "\\:").replace("'", r"\'")
    final = Path(out_override) if out_override else (
        C.OUT_DIR / f"BREATHBODY_{C.sanitize(item_id, 40)}_{time.strftime('%Y%m%d_%H%M')}.mp4"
    )
    C.ffmpeg(
        "-i", str(silent), "-i", str(mix),
        "-vf", f"ass='{ass_arg}'",
        *C.encode_args(19), *C.audio_args("192k"),
        "-shortest", "-movflags", "+faststart", str(final),
    )

    meta = {
        "channel": CHANNEL,
        "handle": cfg["handle"],
        "item_id": item_id,
        "title": item.get("yt_title") or f"{proto['name']} for Deep Calm | {item.get('title', 'Guided Breathwork')}",
        "description": item.get("yt_description") or (
            f"{item.get('title', proto['name'])}\n\n"
            f"Practice: {proto['name']} ({cycles} rounds)\n"
            "Follow the glowing orb: it expands as you inhale and settles as you exhale.\n\n"
            "#breathwork #pranayama #calm #anxietyrelief #mindfulness"
        ),
        "tags": cfg["tags"] + [proto["name"].lower(), "guided breathing"],
        "privacy": cfg["default_privacy"],
        "made_for_kids": cfg["made_for_kids"],
        "category_id": cfg["category_id"],
        "video": str(final),
        "duration": C.media_duration(final),
        "width": w,
        "height": h,
        "fps": fps,
        "sha256": C.sha256_file(final),
        "scheduled_ist": item.get("scheduled_ist", "06:00"),
    }
    meta_path = final.with_suffix(".json")
    meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    C.log(f"rendered {final} ({meta['duration']:.2f}s)")
    C.log(f"metadata {meta_path}")

    if not keep_temp:
        for p in (silent, raw):
            Path(p).unlink(missing_ok=True)
    return meta


def main() -> int:
    ap = argparse.ArgumentParser(description="Breathbody 60fps cloud renderer")
    ap.add_argument("--item-id", default=None)
    ap.add_argument("--seconds", type=int, default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--keep-temp", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    cfg = C.channel_config(CHANNEL)
    queue = C.load_queue(cfg["queue"])
    item = C.pick_next_item(queue, CHANNEL, args.item_id)
    seconds = args.seconds or int(item.get("seconds", cfg["duration_target"]))

    if args.dry_run:
        C.log(json.dumps({"item": item, "seconds": seconds}, indent=2, ensure_ascii=False))
        return 0

    meta = render(item, seconds, args.out, args.keep_temp)
    print(json.dumps(meta, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
