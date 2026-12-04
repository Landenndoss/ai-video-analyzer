"""Speech-to-text for the video's audio track (OpenAI transcription API)."""
import os
from pathlib import Path

from . import video

MAX_BYTES = 24 * 1024 * 1024


def _get(seg, key):
    return seg.get(key) if isinstance(seg, dict) else getattr(seg, key, None)


def transcribe(video_path: Path, workdir: Path, has_audio: bool, duration: float) -> dict:
    """Returns {"status", "message", "segments": [{start, end, text}]}.

    status: ok | no_speech | no_audio | skipped | error. Never raises - a transcript failure
    must not break video upload.
    """
    if not has_audio:
        return {"status": "no_audio", "message": "This video has no audio track.", "segments": []}
    if not os.getenv("OPENAI_API_KEY"):
        return {"status": "skipped", "segments": [],
                "message": "Transcription needs OPENAI_API_KEY in .env (speech-to-text uses OpenAI)."}
    mp3 = workdir / "audio.mp3"
    try:
        video.extract_audio(video_path, mp3)
        if mp3.stat().st_size > MAX_BYTES:
            return {"status": "error", "segments": [], "message": "Audio is too long to transcribe (over 25 MB)."}
        from openai import OpenAI
        model = os.getenv("TRANSCRIBE_MODEL", "whisper-1")
        kw = {"timestamp_granularities": ["segment"]} if model == "whisper-1" else {}
        with mp3.open("rb") as f:
            r = OpenAI().audio.transcriptions.create(
                model=model, file=f, response_format="verbose_json" if model == "whisper-1" else "json", **kw)
        segs = []
        for s in getattr(r, "segments", None) or []:
            text = (_get(s, "text") or "").strip()
            nsp = _get(s, "no_speech_prob") or 0.0
            lp = _get(s, "avg_logprob")
            lp = -0.3 if lp is None else lp
            # Whisper invents words over music/silence/tones; it does so with low confidence (real speech is
            # usually > -0.8). Drop those so the AI never analyzes words nobody said.
            if not text or nsp > 0.7 or lp < -1.2 or (nsp > 0.3 and lp < -1.0):
                continue
            segs.append({"start": round(float(_get(s, "start") or 0), 2),
                         "end": round(float(_get(s, "end") or 0), 2), "text": text})
        if not segs and (getattr(r, "text", "") or "").strip() and not getattr(r, "segments", None):
            segs = [{"start": 0.0, "end": round(duration, 2), "text": r.text.strip()}]  # model gave no timestamps
        if not segs:
            return {"status": "no_speech", "segments": [],
                    "message": "No speech detected (music or silence only)."}
        return {"status": "ok", "message": "", "segments": segs}
    except Exception as e:
        return {"status": "error", "segments": [], "message": f"{type(e).__name__}: {str(e)[:300]}"}
    finally:
        mp3.unlink(missing_ok=True)
