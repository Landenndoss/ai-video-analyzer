"""Builds the provider-neutral context (text + images) the model sees about a video."""
import base64
from pathlib import Path

from . import retention

STAT_LABELS = {
    "views": "Views",
    "avg_watch_time": "Average watch time",
    "full_watch_pct": "Watched full video %",
    "likes": "Likes",
    "comments": "Comments",
    "shares": "Shares",
    "saves": "Saves",
    "new_followers": "New followers",
}


def _b64(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode()


def stats_text(proj: dict) -> str:
    lines = [f"- {STAT_LABELS[k]}: {v}" for k, v in proj["stats"].items() if v]
    return "\n".join(lines) if lines else "(none provided)"


def video_summary(proj: dict) -> str:
    d = proj["video"]
    return (f"{d['duration']}s long, {d['width']}x{d['height']}, ~{d['fps']} fps, "
            f"{'has' if d['has_audio'] else 'no'} audio track (you cannot hear it; only the speech transcript, if any, is given)")


def _ts(t: float) -> str:
    return f"{int(t // 60)}:{t % 60:04.1f}"


def transcript_text(proj: dict) -> str:
    tr = proj.get("transcript")
    if not tr:
        return "Not transcribed. You cannot hear this video's audio."
    if tr["status"] != "ok":
        return f"No transcript available ({tr.get('message') or tr['status']}). You cannot hear this video's audio."
    return "\n".join(f"[{_ts(s['start'])}-{_ts(s['end'])}] {s['text']}" for s in tr["segments"])


def build_context(proj: dict, proj_dir: Path, compare: dict | None = None, compare_analysis: str = "") -> list[dict]:
    parts: list[dict] = []
    sm = proj["sampling"]
    txt = [
        f"# Video: {proj['title']}",
        f"Technical: {video_summary(proj)}",
        "",
        "## Creator-provided TikTok stats",
        stats_text(proj),
    ]
    txt += ["", "## Spoken words (speech-to-text, timestamped; no tone/music/sound effects)", transcript_text(proj)]
    if proj.get("raw_stats"):
        txt += ["", "## Full TikTok analytics (pasted verbatim by creator)", proj["raw_stats"]]
    pts = proj.get("retention_points") or []
    if len(pts) >= 2:
        txt += ["", "## Retention curve (typed by creator)", retention.to_markdown(pts)]
        drops = proj.get("retention_drops") or []
        if drops:
            txt += ["", "Steepest drops (pct-points lost per second):"]
            txt += [f"- {d['t0']:g}s -> {d['t1']:g}s: {d['delta']:+.1f} pts ({d['rate']:+.1f}/s)" for d in drops]
    elif proj.get("retention_image"):
        txt += ["", "## Retention curve", "No typed numbers - read the attached screenshot of the TikTok retention graph."]
    else:
        txt += ["", "## Retention curve",
                "No analytics yet - the video may not be posted. Do a pre-post review: everything you say about "
                "viewer behavior is a PREDICTION from the frames/transcript, not a measurement."]
    if proj.get("notes"):
        txt += ["", "## Creator notes", proj["notes"]]
    if compare:
        txt += [
            "", f"## Earlier video for comparison: {compare['title']}",
            f"Technical: {video_summary(compare)}",
            "Its stats:", stats_text(compare),
        ]
        cp = compare.get("retention_points") or []
        if len(cp) >= 2:
            txt += ["Its retention curve:", retention.to_markdown(cp)]
        if compare_analysis:
            txt += ["Your earlier analysis of it:", compare_analysis[:3500]]
    txt += [
        "",
        "## Frames",
        f"Sampled: {sm['base_fps']:g} fps across the whole video, plus {sm['hook_fps']:g} fps for the first "
        f"{sm['hook_seconds']:g}s (the hook), plus extra frames at detected cuts. Each image is preceded by its "
        f"timestamp. {len(proj['frames'])} frames total. You can request denser frames for any window with get_frames.",
    ]
    parts.append({"type": "text", "text": "\n".join(txt)})

    if proj.get("retention_image"):
        img = proj_dir / proj["retention_image"]
        if img.exists():
            parts.append({"type": "text", "text": "Screenshot of the TikTok retention graph:"})
            parts.append({"type": "image", "media": "image/jpeg", "data": _b64(img)})

    for f in proj["frames"]:
        fp = proj_dir / "frames" / f["file"]
        if fp.exists():
            parts.append({"type": "text", "text": f"[t={f['t']:.2f}s]"})
            parts.append({"type": "image", "media": "image/jpeg", "data": _b64(fp)})
    return parts
