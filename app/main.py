import base64
import json
import os
import shutil
import time
import uuid
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

from . import context, llm, retention, transcribe, video  # noqa: E402

DATA = ROOT / "data" / "projects"
DATA.mkdir(parents=True, exist_ok=True)
MAX_CONTEXT_FRAMES = int(os.getenv("MAX_CONTEXT_FRAMES", "72"))

app = FastAPI(title="Video Analyzer")


# ------------------------------------------------------------------ storage
def pdir(pid: str) -> Path:
    if not pid.replace("_", "").isalnum():
        raise HTTPException(400, "bad id")
    d = DATA / pid
    if not (d / "project.json").exists():
        raise HTTPException(404, "project not found")
    return d


def load(pid: str) -> dict:
    return json.loads((pdir(pid) / "project.json").read_text())


def save(proj: dict) -> None:
    (DATA / proj["id"] / "project.json").write_text(json.dumps(proj, indent=2))


def load_chat(pid: str) -> list[dict]:
    f = pdir(pid) / "chat.json"
    return json.loads(f.read_text()) if f.exists() else []


def save_chat(pid: str, chat: list[dict]) -> None:
    (DATA / pid / "chat.json").write_text(json.dumps(chat, indent=2))


def summary(p: dict) -> dict:
    return {"id": p["id"], "title": p["title"], "created": p["created"], "duration": p["video"]["duration"]}


def read_stats(form) -> dict:
    return {k: str(form.get(k, "") or "").strip() for k in context.STAT_LABELS}


def apply_retention(proj: dict) -> None:
    pts = retention.parse_points(proj.get("retention_text", ""))
    proj["retention_points"] = pts
    proj["retention_drops"] = retention.analyze(pts)


async def save_upload(upload, dest: Path) -> None:
    with dest.open("wb") as out:
        while chunk := await upload.read(1024 * 1024):
            out.write(chunk)


async def store_retention_image(form, d: Path, proj: dict) -> None:
    up = form.get("retention_image")
    if up is not None and getattr(up, "filename", ""):
        raw = d / "retention_raw"
        await save_upload(up, raw)
        await run_in_threadpool(video.to_small_jpeg, raw, d / "retention.jpg")
        raw.unlink(missing_ok=True)
        proj["retention_image"] = "retention.jpg"


# ---------------------------------------------------------------------- API
@app.get("/api/config")
def config():
    return {"provider": llm.provider(), "model": llm.model_name(), "max_context_frames": MAX_CONTEXT_FRAMES}


@app.get("/api/projects")
def list_projects():
    items = [summary(json.loads(f.read_text())) for f in DATA.glob("*/project.json")]
    return sorted(items, key=lambda x: x["created"], reverse=True)


@app.get("/api/projects/{pid}")
def get_project(pid: str):
    return load(pid)


def _process(path: Path, d: Path, base_fps: float, hook_seconds: float, hook_fps: float) -> dict:
    info = video.probe(path)
    scenes = video.detect_scenes(path)
    plan = video.plan_timestamps(info["duration"], scenes, base_fps, hook_seconds, hook_fps, MAX_CONTEXT_FRAMES)
    got = {f["t"]: f for f in video.extract_frames(path, [p["t"] for p in plan], d / "frames", 640)}
    frames = [{"t": p["t"], "kind": p["kind"], "file": got[p["t"]]["file"]} for p in plan if p["t"] in got]
    if not frames:
        raise ValueError("ffmpeg could not extract any frames from that video.")
    return {"video": info, "frames": frames, "scenes": scenes}


def _num(form, key, default, lo, hi):
    try:
        return min(max(float(form.get(key) or default), lo), hi)
    except ValueError:
        return default


@app.post("/api/projects")
async def create_project(request: Request):
    form = await request.form()
    up = form.get("video")
    if up is None or not getattr(up, "filename", ""):
        raise HTTPException(400, "Choose a video file.")
    pid = f"{time.strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:4]}"
    d = DATA / pid
    d.mkdir(parents=True)
    try:
        ext = Path(up.filename).suffix.lower() or ".mp4"
        vpath = d / f"video{ext}"
        await save_upload(up, vpath)
        sampling = {
            "base_fps": _num(form, "base_fps", 1, 0.25, 4),
            "hook_seconds": _num(form, "hook_seconds", 3, 0, 10),
            "hook_fps": _num(form, "hook_fps", 4, 1, 8),
        }
        processed = await run_in_threadpool(_process, vpath, d, sampling["base_fps"], sampling["hook_seconds"], sampling["hook_fps"])
    except Exception as e:  # bad upload / ffmpeg failure: don't leave junk behind
        shutil.rmtree(d, ignore_errors=True)
        raise HTTPException(400, f"Could not process video: {e}")
    if form.get("transcribe"):
        transcript = await run_in_threadpool(
            transcribe.transcribe, vpath, d, processed["video"]["has_audio"], processed["video"]["duration"])
    else:
        transcript = {"status": "skipped", "message": "Transcription was turned off for this video.", "segments": []}
    proj = {
        "id": pid,
        "transcript": transcript,
        "title": (form.get("title") or "").strip() or Path(up.filename).stem,
        "created": time.time(),
        "video_file": vpath.name,
        "sampling": sampling,
        "stats": read_stats(form),
        "retention_text": form.get("retention_text", "") or "",
        "notes": (form.get("notes") or "").strip(),
        "raw_stats": (form.get("raw_stats") or "").strip()[:6000],
        "compare_with": (form.get("compare_with") or "") or None,
        **processed,
    }
    await store_retention_image(form, d, proj)
    apply_retention(proj)
    save(proj)
    return proj


@app.put("/api/projects/{pid}/stats")
async def update_stats(pid: str, request: Request):
    proj = load(pid)
    form = await request.form()
    proj["title"] = (form.get("title") or "").strip() or proj["title"]
    proj["stats"] = read_stats(form)
    proj["retention_text"] = form.get("retention_text", "") or ""
    proj["notes"] = (form.get("notes") or "").strip()
    proj["raw_stats"] = (form.get("raw_stats") or "").strip()[:6000]
    await store_retention_image(form, pdir(pid), proj)
    apply_retention(proj)
    save(proj)
    return proj


@app.post("/api/projects/{pid}/transcribe")
async def retranscribe(pid: str):
    proj = load(pid)
    d = pdir(pid)
    proj["transcript"] = await run_in_threadpool(
        transcribe.transcribe, d / proj["video_file"], d, proj["video"]["has_audio"], proj["video"]["duration"])
    save(proj)
    return proj


@app.delete("/api/projects/{pid}")
def delete_project(pid: str):
    shutil.rmtree(pdir(pid))
    return {"ok": True}


@app.get("/api/projects/{pid}/chat")
def get_chat(pid: str):
    return load_chat(pid)


class ChatIn(BaseModel):
    message: str


def sse(ev: dict) -> str:
    return f"data: {json.dumps(ev)}\n\n"


@app.post("/api/projects/{pid}/chat")
def chat(pid: str, body: ChatIn):
    proj = load(pid)
    d = pdir(pid)
    history = load_chat(pid)
    user_msg = {"role": "user", "text": body.message.strip(), "ts": time.time()}
    if not user_msg["text"]:
        raise HTTPException(400, "empty message")

    def zoom_fn(start, end, fps, limit):
        dur = proj["video"]["duration"]
        start, end = max(0.0, start), min(end, dur - 0.05)
        if end < start:
            return []
        n = min(int((end - start) * fps) + 1, limit, 16)
        times = [round(start + i / fps, 2) for i in range(n)]
        got = video.extract_frames(d / proj["video_file"], times, d / "zoom", 768)
        return [{"t": g["t"], "url": f"/media/{pid}/zoom/{g['file']}",
                 "b64": base64.b64encode((d / "zoom" / g["file"]).read_bytes()).decode()} for g in got]

    def gen():
        try:
            compare, compare_analysis = None, ""
            if proj.get("compare_with") and (DATA / proj["compare_with"] / "project.json").exists():
                compare = load(proj["compare_with"])
                prior = [m for m in load_chat(compare["id"]) if m["role"] == "assistant"]
                compare_analysis = prior[0]["text"] if prior else ""
            ctx = context.build_context(proj, d, compare, compare_analysis)
            zooms = []
            for ev in llm.run_turn(ctx, history + [user_msg], zoom_fn):
                if ev["type"] == "zoom":
                    zooms.append({k: ev[k] for k in ("start", "end", "frames")})
                if ev["type"] == "final":
                    asst = {"role": "assistant", "text": ev["text"], "ts": time.time(), "zooms": zooms}
                    save_chat(pid, history + [user_msg, asst])
                yield sse(ev)
        except Exception as e:
            yield sse({"type": "error", "message": f"{type(e).__name__}: {e}"})

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


# ------------------------------------------------------------------- static
app.mount("/media", StaticFiles(directory=DATA), name="media")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html")
