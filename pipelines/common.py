"""
cloud-animation-studio :: pipelines/common.py
=============================================
Shared, GPU-agnostic helpers for every cloud pipeline.

Runs identically on:
  * Google Colab free NVIDIA T4  (GPU: h264_nvenc, faster-whisper large-v3)
  * GitHub Actions ubuntu-latest (CPU: libx264, faster-whisper base/small)

Nothing here touches the local Windows laptop. All paths are repo-relative and
all heavy work shells out to ffmpeg / whisper / TTS inside the cloud VM.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "channels.json"
OUT_DIR = Path(os.environ.get("STUDIO_OUT", ROOT / "out"))
CACHE_DIR = Path(os.environ.get("STUDIO_CACHE", ROOT / ".cache"))
ASSETS_DIR = ROOT / "assets"

for _d in (OUT_DIR, CACHE_DIR, ASSETS_DIR):
    _d.mkdir(parents=True, exist_ok=True)


# --------------------------------------------------------------------------- #
# logging
# --------------------------------------------------------------------------- #
def log(msg: str) -> None:
    print(f"[cloud-studio] {msg}", flush=True)


def banner(msg: str) -> None:
    log("=" * 72)
    log(msg)
    log("=" * 72)


# --------------------------------------------------------------------------- #
# config
# --------------------------------------------------------------------------- #
def load_config() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def channel_config(key: str) -> dict:
    cfg = load_config()
    key = key.upper().strip()
    if key not in cfg["channels"]:
        raise SystemExit(f"Unknown channel {key!r}. Options: {list(cfg['channels'])}")
    ch = dict(cfg["channels"][key])
    ch["key"] = key
    ch["timezone"] = cfg.get("timezone", "Asia/Kolkata")
    ch["default_privacy"] = cfg.get("default_privacy", "private")
    return ch


# --------------------------------------------------------------------------- #
# shell
# --------------------------------------------------------------------------- #
def sh(cmd: Sequence[str] | str, check: bool = True, quiet: bool = False) -> subprocess.CompletedProcess:
    """Run a command, raising with the last 40 lines of stderr on failure."""
    if isinstance(cmd, str):
        shell_cmd = cmd
        printable = cmd
    else:
        shell_cmd = [str(c) for c in cmd]
        printable = " ".join(str(c) for c in cmd)
    if not quiet:
        log(f"$ {printable[:400]}")
    proc = subprocess.run(
        shell_cmd,
        shell=isinstance(cmd, str),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
    )
    if check and proc.returncode != 0:
        tail = "\n".join((proc.stderr or proc.stdout or "").strip().splitlines()[-40:])
        raise RuntimeError(f"command failed ({proc.returncode}): {printable}\n{tail}")
    return proc


def ffmpeg(*args: str, check: bool = True, quiet: bool = False) -> subprocess.CompletedProcess:
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *map(str, args)]
    return sh(cmd, check=check, quiet=quiet)


def has_encoder(name: str) -> bool:
    try:
        out = sh(["ffmpeg", "-hide_banner", "-h", "encoder=" + name], check=False, quiet=True)
        return name in (out.stdout + out.stderr)
    except Exception:
        return False


def has_nvenc() -> bool:
    if not has_encoder("h264_nvenc"):
        return False
    probe = sh(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
         "-i", "color=c=black:s=256x256:d=0.1", "-c:v", "h264_nvenc",
         "-f", "null", "-"],
        check=False, quiet=True,
    )
    return probe.returncode == 0


_ENCODER_CACHE: dict[str, str] = {}


def video_encoder() -> str:
    """h264_nvenc when a real GPU is present (Colab T4), else libx264."""
    if "v" not in _ENCODER_CACHE:
        _ENCODER_CACHE["v"] = "h264_nvenc" if has_nvenc() else "libx264"
        log(f"video encoder -> {_ENCODER_CACHE['v']}")
    return _ENCODER_CACHE["v"]


def encode_args(crf: int = 20, preset: str = "p5") -> list[str]:
    """Quality-targeted encoder flags for the detected encoder."""
    enc = video_encoder()
    if enc == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", preset, "-rc", "vbr",
                "-cq", str(crf), "-b:v", "0", "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-preset", "medium", "-crf", str(crf),
            "-pix_fmt", "yuv420p", "-profile:v", "high", "-level", "4.2"]


def audio_args(bitrate: str = "192k") -> list[str]:
    return ["-c:a", "aac", "-b:a", bitrate, "-ar", "48000", "-ac", "2"]


# --------------------------------------------------------------------------- #
# hashing / history (duplicate prevention)
# --------------------------------------------------------------------------- #
def sha256_file(path: str | Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(chunk)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def history_path(channel_key: str) -> Path:
    return ROOT / "uploader" / "history" / f"uploaded_history_{channel_key.lower()}.json"


def load_history(channel_key: str) -> dict:
    p = history_path(channel_key)
    if not p.exists():
        return {"uploads": []}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        data.setdefault("uploads", [])
        return data
    except Exception:
        return {"uploads": []}


def save_history(channel_key: str, data: dict) -> None:
    p = history_path(channel_key)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def already_uploaded(channel_key: str, digest: str) -> bool:
    return any(u.get("sha256") == digest for u in load_history(channel_key)["uploads"])


def record_upload(channel_key: str, digest: str, meta: dict) -> None:
    data = load_history(channel_key)
    data["uploads"].append({"sha256": digest, **meta})
    save_history(channel_key, data)


# --------------------------------------------------------------------------- #
# queue handling
# --------------------------------------------------------------------------- #
def load_queue(path: str | Path) -> list[dict]:
    p = Path(path)
    if not p.is_absolute():
        p = ROOT / p
    with open(p, encoding="utf-8") as fh:
        data = json.load(fh)
    if isinstance(data, dict):
        data = data.get("items", [])
    return list(data)


def pick_next_item(queue: list[dict], channel_key: str, forced_id: str | None = None) -> dict:
    """First queue item that has not been produced/uploaded yet."""
    done = {u.get("item_id") for u in load_history(channel_key)["uploads"]}
    if forced_id:
        for item in queue:
            if item.get("id") == forced_id:
                return item
        raise SystemExit(f"queue item {forced_id!r} not found")
    for item in queue:
        if item.get("id") not in done:
            return item
    # queue exhausted -> recycle the oldest so autopilot never dies silently
    log("queue exhausted, recycling the first item")
    return queue[0]


# --------------------------------------------------------------------------- #
# audio utilities
# --------------------------------------------------------------------------- #
def wav_duration(path: str | Path) -> float:
    with wave.open(str(path), "rb") as wf:
        return wf.getnframes() / float(wf.getframerate())


def media_duration(path: str | Path) -> float:
    proc = sh(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        check=False, quiet=True,
    )
    try:
        return float((proc.stdout or "0").strip().splitlines()[0])
    except Exception:
        return 0.0


def probe(path: str | Path) -> dict:
    proc = sh(
        ["ffprobe", "-v", "error", "-print_format", "json",
         "-show_streams", "-show_format", str(path)],
        check=False, quiet=True,
    )
    try:
        return json.loads(proc.stdout)
    except Exception:
        return {}


def normalize_voice(src: str | Path, dst: str | Path, target_peak_db: float = -3.0) -> Path:
    """EBU R128 loudness normalisation so every TTS line sits at the same level."""
    ffmpeg(
        "-i", str(src),
        "-af", f"loudnorm=I=-16:TP={target_peak_db}:LRA=11,aresample=48000",
        "-ac", "2", str(dst),
    )
    return Path(dst)


def mix_voice_music(
    voice: str | Path,
    music: str | Path | None,
    dst: str | Path,
    music_gain_db: float = -22.0,
    duration: float | None = None,
    duck: bool = True,
) -> Path:
    """Voice + music bed with optional sidechain ducking, normalised to -14 LUFS."""
    dst = Path(dst)
    if music and Path(music).exists():
        chain = (
            f"[1:a]volume={music_gain_db}dB,aresample=48000[m];"
            + ("[m][0:a]sidechaincompress=threshold=0.03:ratio=8:attack=8:release=350[duck];"
               "[0:a][duck]amix=inputs=2:duration=first:dropout_transition=0,"
               if duck else "[0:a][m]amix=inputs=2:duration=first:dropout_transition=0,")
            + "loudnorm=I=-14:TP=-1.5:LRA=11[a]"
        )
        args = ["-i", str(voice), "-stream_loop", "-1", "-i", str(music),
                "-filter_complex", chain, "-map", "[a]"]
    else:
        args = ["-i", str(voice), "-af", "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000"]

    if duration:
        args += ["-t", f"{duration:.3f}"]
    args += ["-c:a", "pcm_s16le", str(dst)]
    ffmpeg(*args)
    return dst


# --------------------------------------------------------------------------- #
# TTS
# --------------------------------------------------------------------------- #
async def _edge_tts(text: str, voice: str, rate: str, pitch: str, dst: Path) -> None:
    import edge_tts

    kwargs: dict[str, Any] = {"rate": rate}
    if pitch and pitch != "+0Hz":
        kwargs["pitch"] = pitch
    communicate = edge_tts.Communicate(text, voice, **kwargs)
    await communicate.save(str(dst))


def tts_edge(text: str, voice: str, dst: str | Path, rate: str = "+0%", pitch: str = "+0Hz") -> Path:
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    asyncio.run(_edge_tts(text, voice, rate, pitch, dst))
    if not dst.exists() or dst.stat().st_size < 1024:
        raise RuntimeError(f"edge-tts produced no audio for voice {voice}")
    return dst


def kokoro_available() -> bool:
    model = os.environ.get("KOKORO_MODEL", "")
    voices = os.environ.get("KOKORO_VOICES", "")
    try:
        import kokoro_onnx  # noqa: F401
    except Exception:
        return False
    return bool(model and voices and Path(model).exists() and Path(voices).exists())


def tts_kokoro(text: str, voice: str, dst: str | Path, speed: float = 0.9) -> Path:
    """Calm 24 kHz Kokoro voice. Falls back to edge-tts when weights are absent."""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not kokoro_available():
        log("kokoro weights missing -> falling back to edge-tts en-US-AriaNeural")
        return tts_edge(text, "en-US-AriaNeural", dst, rate="-8%")

    import numpy as np
    import soundfile as sf
    from kokoro_onnx import Kokoro

    kokoro = Kokoro(os.environ["KOKORO_MODEL"], os.environ["KOKORO_VOICES"])
    samples, sr = kokoro.create(text, voice=voice, speed=speed, lang="en-us")
    sf.write(str(dst), np.asarray(samples, dtype="float32"), sr)
    return dst


def tts(text: str, dst: str | Path, engine: str = "edge", **kw) -> Path:
    if engine == "kokoro":
        return tts_kokoro(text, kw.get("name", "af_heart"), dst, float(kw.get("speed", 0.9)))
    return tts_edge(
        text,
        kw.get("name", "en-US-AriaNeural"),
        dst,
        rate=kw.get("rate", "+0%"),
        pitch=kw.get("pitch", "+0Hz"),
    )


def fit_audio(src: str | Path, dst: str | Path, target_seconds: float) -> Path:
    """Pitch-preserving atempo stretch so narration fills the master exactly."""
    cur = media_duration(src)
    if cur <= 0.05:
        raise RuntimeError(f"empty audio: {src}")
    ratio = max(0.75, min(1.6, cur / target_seconds))
    ffmpeg(
        "-i", str(src),
        "-filter:a", f"atempo={ratio:.5f},loudnorm=I=-16:TP=-3:LRA=11,aresample=48000",
        "-ac", "2", str(dst),
    )
    return Path(dst)


# --------------------------------------------------------------------------- #
# speech -> word timings
# --------------------------------------------------------------------------- #
def whisper_words(audio: str | Path, model_size: str | None = None) -> list[dict]:
    """
    Word-level timings from Whisper. Prefers faster-whisper (CUDA on T4),
    falls back to openai-whisper, then silently to None so callers can estimate.
    """
    model_size = model_size or os.environ.get("WHISPER_MODEL", "base")
    device = os.environ.get("WHISPER_DEVICE") or ("cuda" if os.environ.get("CUDA_VISIBLE_DEVICES") else "cpu")
    try:
        from faster_whisper import WhisperModel

        compute = "float16" if device == "cuda" else "int8"
        model = WhisperModel(model_size, device=device, compute_type=compute)
        segments, _ = model.transcribe(str(audio), word_timestamps=True, vad_filter=True)
        words: list[dict] = []
        for seg in segments:
            for w in seg.words or []:
                token = (w.word or "").strip()
                if token:
                    words.append({"word": token, "start": float(w.start), "end": float(w.end)})
        if words:
            log(f"faster-whisper {model_size} -> {len(words)} words")
            return words
    except Exception as exc:  # pragma: no cover - depends on install
        log(f"faster-whisper unavailable ({exc})")

    try:
        import whisper

        model = whisper.load_model(model_size, device=device)
        result = model.transcribe(str(audio), word_timestamps=True)
        words = []
        for seg in result.get("segments", []):
            for w in seg.get("words", []) or []:
                words.append({"word": w["word"].strip(), "start": float(w["start"]), "end": float(w["end"])})
        if words:
            log(f"openai-whisper {model_size} -> {len(words)} words")
            return words
    except Exception as exc:  # pragma: no cover
        log(f"openai-whisper unavailable ({exc})")
    return []


def estimate_words(text: str, duration: float, lead_in: float = 0.35, tail: float = 0.55) -> list[dict]:
    """Deterministic fallback timings weighted by word length."""
    tokens = [t for t in re.split(r"\s+", text.strip()) if t]
    if not tokens:
        return []
    span = max(0.5, duration - lead_in - tail)
    weights = [max(2.0, len(re.sub(r"[^\w\u0900-\u097F]", "", t))) for t in tokens]
    total = sum(weights)
    words, cursor = [], lead_in
    for token, weight in zip(tokens, weights):
        step = span * weight / total
        words.append({"word": token, "start": cursor, "end": cursor + step * 0.92})
        cursor += step
    return words


def word_timings(audio: str | Path, text: str) -> list[dict]:
    words = whisper_words(audio)
    if words:
        return words
    log("using deterministic proportional word timings")
    return estimate_words(text, media_duration(audio))


# --------------------------------------------------------------------------- #
# subtitles (ASS)
# --------------------------------------------------------------------------- #
@dataclass
class CaptionStyle:
    font: str = "DejaVu Sans"
    size: int = 64
    bold: int = -1
    primary: str = "&H00FFFFFF"
    active: str = "&H0000E5FF"
    outline: str = "&H00101010"
    back: str = "&H80000000"
    outline_w: float = 4.0
    shadow: float = 0.0
    margin_v: int = 140
    margin_l: int = 80
    margin_r: int = 80
    max_words: int = 4
    uppercase: bool = False
    border_style: int = 1


STYLES: dict[str, CaptionStyle] = {
    "calm_soft": CaptionStyle(font="DejaVu Sans", size=58, primary="&H00FFF6EC",
                              active="&H00FFD9A0", outline="&H00321E14", outline_w=3.2,
                              margin_v=260, max_words=4),
    "neon_pop": CaptionStyle(font="DejaVu Sans", size=92, primary="&H00FFFFFF",
                             active="&H00FF3BE0", outline="&H00051018", outline_w=7.0,
                             margin_v=430, max_words=3, uppercase=True, shadow=2.0),
    "hindi_story": CaptionStyle(font="Noto Sans Devanagari", size=54, primary="&H00FFFFFF",
                                active="&H0067D9FF", outline="&H00120A06", outline_w=4.0,
                                margin_v=92, margin_l=140, margin_r=140, max_words=6),
    "kids_toon": CaptionStyle(font="DejaVu Sans", size=74, primary="&H00FFFFFF",
                              active="&H004FD9FF", outline="&H00101820", outline_w=6.0,
                              margin_v=150, max_words=4),
}


def _ass_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h:01d}:{m:02d}:{s:05.2f}"


def chunk_words(words: list[dict], max_words: int) -> list[list[dict]]:
    chunks, cur = [], []
    for w in words:
        cur.append(w)
        if len(cur) >= max_words or w["word"].endswith((".", "!", "?", "।", ",")):
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    return chunks


def build_ass(
    words: list[dict],
    dst: str | Path,
    style_name: str = "calm_soft",
    width: int = 1080,
    height: int = 1920,
    total_duration: float | None = None,
    title: str | None = None,
) -> Path:
    """
    Word-synced ASS captions: whole line stays visible while the spoken word is
    recoloured, which reads far better than one-word-at-a-time flashes.
    """
    st = STYLES.get(style_name, STYLES["calm_soft"])
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)

    header = f"""[Script Info]
; generated by cloud-animation-studio
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Main,{st.font},{st.size},{st.primary},{st.active},{st.outline},{st.back},{st.bold},0,0,0,100,100,0.6,0,{st.border_style},{st.outline_w},{st.shadow},2,{st.margin_l},{st.margin_r},{st.margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines: list[str] = []
    if title:
        lines.append(
            f"Dialogue: 1,{_ass_time(0)},{_ass_time(2.6)},Main,,0,0,0,,"
            f"{{\\fad(300,400)\\fs{int(st.size * 1.25)}}}{title}"
        )

    for chunk in chunk_words(words, st.max_words):
        if not chunk:
            continue
        start = chunk[0]["start"]
        end = chunk[-1]["end"]
        # per-word highlight event, whole chunk text on every event
        for i, active in enumerate(chunk):
            s = active["start"] if i else start
            e = chunk[i + 1]["start"] if i + 1 < len(chunk) else end + 0.18
            pieces = []
            for j, w in enumerate(chunk):
                token = w["word"].upper() if st.uppercase else w["word"]
                token = token.replace("{", "(").replace("}", ")")
                if j == i:
                    pieces.append(f"{{\\c{st.active}\\fscx106\\fscy106}}{token}{{\\c{st.primary}\\fscx100\\fscy100}}")
                else:
                    pieces.append(token)
            text = " ".join(pieces)
            lines.append(
                f"Dialogue: 0,{_ass_time(s)},{_ass_time(e)},Main,,0,0,0,,"
                f"{{\\fad(90,90)}}{text}"
            )

    if total_duration and lines:
        pass
    dst.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")
    return dst


def burn_subs(input_video: str | Path, ass_file: str | Path, dst: str | Path) -> Path:
    """Burn ASS subtitles. ass path is escaped for the filtergraph."""
    ass_path = str(ass_file).replace("\\", "/").replace(":", "\\:")
    ass_path = ass_path.replace("'", r"\'").replace("[", r"\[").replace("]", r"\]")
    ffmpeg(
        "-i", str(input_video),
        "-vf", f"ass='{ass_path}'",
        *encode_args(20), *audio_args(),
        str(dst),
    )
    return Path(dst)


# --------------------------------------------------------------------------- #
# music beds (synthesised, so the repo ships zero copyrighted audio)
# --------------------------------------------------------------------------- #
def make_pad(dst: str | Path, seconds: float = 90.0, root_hz: float = 432.0, gain_db: float = -20) -> Path:
    """432 Hz ambient pad: detuned sine stack with slow tremolo."""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    partials = [(1.0, 3000), (1.5, 3800), (2.0, 4400)]
    inputs, filters, labels = [], [], []
    for idx, (mult, _hz) in enumerate(partials):
        freq = root_hz * mult
        inputs += ["-f", "lavfi", "-i", f"sine=frequency={freq:.3f}:sample_rate=48000:duration={seconds:.2f}"]
        filters.append(f"[{idx}:a]volume={1.0 / (idx + 1.6):.3f}[p{idx}]")
        labels.append(f"[p{idx}]")
    chain = (
        ";".join(filters)
        + f";{''.join(labels)}amix=inputs={len(partials)}:duration=longest,"
        + "tremolo=f=0.1:d=0.35,lowpass=f=1400,aecho=0.8:0.6:900:0.35,"
        + f"volume={gain_db}dB,afade=t=in:st=0:d=4,afade=t=out:st={max(0, seconds - 5)}:d=5[a]"
    )
    ffmpeg(*inputs, "-filter_complex", chain, "-map", "[a]", "-ac", "2", str(dst))
    return dst


def make_synthwave_bed(dst: str | Path, seconds: float = 60.0, bpm: float = 100.0, gain_db: float = -22) -> Path:
    """Neon synthwave: pulsing bass + arpeggio + airy pad, fully synthesised."""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    beat = 60.0 / bpm
    bass_seq = [55.0, 55.0, 65.41, 49.0]
    arp_seq = [220.0, 261.63, 329.63, 392.0, 329.63, 261.63]
    inputs: list[str] = []
    parts: list[str] = []
    gran = 0.5  # seconds per note

    n_bass = int(seconds / (beat * len(bass_seq))) + 1
    for i in range(n_bass):
        for j, freq in enumerate(bass_seq):
            inputs += ["-f", "lavfi", "-i",
                       f"sine=frequency={freq:.2f}:sample_rate=48000:duration={beat:.3f}"]
    for i in range(int(seconds / gran) + 1):
        freq = arp_seq[i % len(arp_seq)]
        inputs += ["-f", "lavfi", "-i",
                   f"sine=frequency={freq:.2f}:sample_rate=48000:duration={gran:.3f}"]

    for idx in range(len(inputs) // 5):
        parts.append(f"[{idx}:a]")
    chain = (
        "".join(parts)
        + f"concat=n={len(parts)}:v=0:a=1,"
        + "aecho=0.8:0.5:180:0.25,lowpass=f=5200,"
        + f"volume={gain_db}dB,afade=t=in:st=0:d=1.5,afade=t=out:st={max(0, seconds - 4)}:d=4[a]"
    )
    ffmpeg(*inputs, "-filter_complex", chain, "-map", "[a]", "-ac", "2", str(dst))
    return dst


def make_foley(dst: str | Path, kind: str = "rain", seconds: float = 60.0, gain_db: float = -24) -> Path:
    """Rain / flute-ish monsoon bed for the Hindi channel (no samples needed)."""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if kind == "rain":
        chain = (
            "anoisesrc=color=pink:sample_rate=48000:duration="
            f"{seconds:.2f}:amplitude=0.5,highpass=f=400,lowpass=f=7000,"
            f"tremolo=f=0.3:d=0.15,volume={gain_db}dB,"
            f"afade=t=in:st=0:d=3,afade=t=out:st={max(0, seconds - 4)}:d=4[a]"
        )
    else:  # bansuri-like breathy flute pad
        chain = (
            f"sine=frequency=329.63:sample_rate=48000:duration={seconds:.2f},"
            "vibrato=f=5.2:d=0.4,aecho=0.8:0.5:420:0.3,"
            f"volume={gain_db}dB,afade=t=in:st=0:d=4,afade=t=out:st={max(0, seconds - 5)}:d=5[a]"
        )
    ffmpeg("-f", "lavfi", "-i", chain.split("[a]")[0], "-map", "0:a", "-ac", "2", str(dst))
    return dst


def music_bed(kind: str, dst: str | Path, seconds: float, gain_db: float = -22) -> Path:
    dst = Path(dst)
    if dst.exists() and abs(media_duration(dst) - seconds) < 1.0:
        return dst
    if kind.startswith("pad"):
        return make_pad(dst, seconds + 5, gain_db=gain_db)
    if kind.startswith("synth"):
        return make_synthwave_bed(dst, seconds + 4, gain_db=gain_db)
    return make_foley(dst, "rain" if "monsoon" in kind else "flute", seconds + 5, gain_db=gain_db)


# --------------------------------------------------------------------------- #
# concat helper
# --------------------------------------------------------------------------- #
def concat_videos(parts: Iterable[str | Path], dst: str | Path, reencode: bool = True) -> Path:
    parts = [str(p) for p in parts]
    dst = Path(dst)
    if len(parts) == 1:
        shutil.copyfile(parts[0], dst)
        return dst
    listing = dst.with_suffix(".txt")
    listing.write_text("".join(f"file '{Path(p).as_posix()}'\n" for p in parts), encoding="utf-8")
    if reencode:
        ffmpeg("-f", "concat", "-safe", "0", "-i", str(listing),
               *encode_args(20), *audio_args(), str(dst))
    else:
        ffmpeg("-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(dst))
    listing.unlink(missing_ok=True)
    return dst


def sanitize(name: str, max_len: int = 70) -> str:
    cleaned = re.sub(r"[^\w\s\u0900-\u097F-]", "", name, flags=re.UNICODE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return (cleaned[:max_len] or "video").strip()
