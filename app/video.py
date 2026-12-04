"""ffmpeg helpers: probing, frame sampling plan, frame extraction."""
import json
import math
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def probe(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout
    data = json.loads(out)
    v = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    if not v:
        raise ValueError("No video stream found in that file.")
    duration = float(data.get("format", {}).get("duration") or v.get("duration") or 0)
    if duration <= 0:
        raise ValueError("Could not determine video duration.")
    w, h = int(v["width"]), int(v["height"])
    rot = 0
    for sd in v.get("side_data_list") or []:
        if "rotation" in sd:
            rot = int(float(sd["rotation"]))
    rot = rot or int(v.get("tags", {}).get("rotate", 0) or 0)
    if abs(rot) in (90, 270):
        w, h = h, w
    try:
        num, den = v.get("avg_frame_rate", "0/1").split("/")
        fps = float(num) / float(den) if float(den) else 0.0
    except ValueError:
        fps = 0.0
    has_audio = any(s.get("codec_type") == "audio" for s in data["streams"])
    return {"duration": round(duration, 2), "width": w, "height": h, "fps": round(fps, 2), "has_audio": has_audio}


def detect_scenes(path: Path, threshold: float = 0.35) -> list[float]:
    """Timestamps (seconds) of hard cuts / big visual changes."""
    p = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(path), "-vf", f"select='gt(scene,{threshold})',showinfo", "-an", "-f", "null", "-"],
        capture_output=True, text=True,
    )
    return [float(m) for m in re.findall(r"pts_time:([\d.]+)", p.stderr)]


def plan_timestamps(duration: float, scene_times: list[float], base_fps: float = 1.0,
                    hook_seconds: float = 3.0, hook_fps: float = 4.0, max_frames: int = 72) -> list[dict]:
    """Decide which timestamps to sample.

    base  : uniform sampling over the whole video (aligns with TikTok's ~1 point/sec retention curve)
    hook  : dense sampling in the first few seconds, where most viewers decide to stay or leave
    scene : extra frames at detected cuts
    Priority when over budget: base > hook > scene.
    """
    end = max(duration - 0.05, 0.0)

    def clamp(t):
        return round(min(max(t, 0.0), end), 2)

    base, hook, scene = [], [], []
    step = 1.0 / max(base_fps, 0.05)
    t = 0.0
    while t <= end + 1e-6:
        base.append(clamp(t))
        t += step
    t, hook_end = 0.0, min(hook_seconds, duration)
    hstep = 1.0 / max(hook_fps, 0.05)
    while t < hook_end - 1e-6:
        hook.append(clamp(t))
        t += hstep

    taken = set(base)
    hook = [h for h in dict.fromkeys(hook) if h not in taken]
    taken |= set(hook)
    for s in scene_times:
        s = clamp(s)
        if all(abs(s - x) >= 0.3 for x in taken):
            scene.append(s)
            taken.add(s)

    base = sorted(set(base))
    if len(base) > max_frames:
        stride = math.ceil(len(base) / max_frames)
        base = base[::stride]
    room = max_frames - len(base)
    chosen = [(t, "base") for t in base]
    chosen += [(t, "hook") for t in hook[:max(room, 0)]]
    room -= min(room, len(hook))
    chosen += [(t, "scene") for t in scene[:max(room, 0)]]
    chosen.sort()
    return [{"t": t, "kind": k} for t, k in chosen]


def _extract_one(video: Path, t: float, out: Path, size: int, quality: int = 3) -> bool:
    if out.exists() and out.stat().st_size > 0:
        return True
    r = subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1",
         "-vf", f"scale={size}:{size}:force_original_aspect_ratio=decrease", "-q:v", str(quality), str(out)],
        capture_output=True,
    )
    return r.returncode == 0 and out.exists() and out.stat().st_size > 0


def frame_name(t: float) -> str:
    return f"{int(round(t * 100)):06d}.jpg"


def extract_frames(video: Path, times: list[float], outdir: Path, size: int = 640) -> list[dict]:
    """Extract frames at given timestamps in parallel. Returns [{t, file}] for those that succeeded."""
    outdir.mkdir(parents=True, exist_ok=True)

    def work(t):
        f = frame_name(t)
        return {"t": t, "file": f} if _extract_one(video, t, outdir / f, size) else None

    with ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(work, times))
    return [r for r in results if r]


def extract_audio(src: Path, dst: Path) -> None:
    """Mono 16 kHz low-bitrate MP3 (~0.4 MB/min) - small enough for the transcription API's 25 MB limit."""
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", str(dst)],
        check=True, capture_output=True,
    )


def to_small_jpeg(src: Path, dst: Path, size: int = 1280) -> None:
    """Normalize an uploaded screenshot to a reasonably sized JPEG."""
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(src), "-vf",
         f"scale={size}:{size}:force_original_aspect_ratio=decrease", "-q:v", "3", str(dst)],
        check=True, capture_output=True,
    )
