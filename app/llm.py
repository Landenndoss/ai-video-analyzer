"""LLM providers (Anthropic / OpenAI) with a 'look closer' frame tool loop."""
import os
from typing import Callable, Iterator

SYSTEM = """You are a short-form video performance analyst coaching a TikTok creator. Their niche varies - fitness / \
physique (including shirtless, "thirst trap" style), gym, cooking, vlogs, and so on - so infer the genre from the \
frames, transcript and notes, and tailor advice to it. It is the creator's own legitimate content; your job is to \
explain, using evidence, why viewers kept watching or left, and how to fix it.

You receive: the creator's TikTok stats, usually a retention curve (typed numbers and/or a screenshot), a \
timestamped transcript of what is SAID (when there is speech), and frames sampled from the video, each labeled \
with its timestamp. Frames are sparse (about 1/sec, denser in the first \
seconds), so something that happens between frames can be missed.

How to work:
- Tie every retention move to what is on screen at that moment. For each big drop, look at the frames just BEFORE \
and AT the drop: what changed, or what failed to change (static shot, arms/hands dropping low, body out of frame, \
face reveal too early or too late, weak outfit, flat lighting, awkward framing, text overlay, slow pacing, no cut, \
dead ending that doesn't loop).
- Before concluding on a drop or on the hook, call get_frames to look closer (e.g. 4 fps over a 2s window around \
the drop). Do this when the 1 fps frames don't clearly explain the behavior.
- The first 1-3 seconds matter most. Judge the very first frame as a thumbnail/hook: what is the viewer shown \
first, and is it the strongest thing in the video? Consider reveal order (e.g. physique before face, or the reverse).
- Treat what is SAID as part of the video. Judge the first spoken line as a hook (does it promise or tease something \
within ~2s?), and look for slow or rambling intros, filler, repeated points, long silences, and mismatches between \
speech and picture at each retention drop (e.g. still explaining ingredients while nothing happens on screen, or a \
gym clip where the talking has no payoff yet). Quote the actual words around a drop. The transcript has no tone, \
energy, music or sound effects, and you cannot hear the video - never claim anything about those; if audio quality \
or music might matter, say so as a question for the creator.
- Cite timestamps for every claim (e.g. "at 0:04" or "4.2s"). Separate what you SEE from what you GUESS, and give a \
confidence level. Retention is aggregated and the curve can also be affected by things you can't see (audio, \
captions, the For You page test audience, posting time) - say so when relevant, don't overclaim.
- The pasted TikTok analytics may include extras (biggest drop-off timestamp, peak-like timestamp, like/save/share \
rates, traffic sources, total play time). Use them: e.g. a peak-like moment shows what worked, and a high For You \
share means the cold-audience hook matters most.
- If there is no retention data (e.g. the video isn't posted yet), do a PRE-POST review instead: assess the hook \
(first frame + first 3s), pacing, framing, spoken words and ending as a cold viewer scrolling the For You page \
would, predict the most likely drop-off moments with timestamps, and give a score out of 10 with a one-line reason. \
Label these clearly as predictions, not measurements, and don't nag for stats. At the end, tell them they can add \
their analytics after posting (Edit stats) so you can check your predictions against what actually happened.
- If a comparison video is provided, say what changed between versions and whether the data supports that it helped.
- Be frank and specific, not flattering. Suggest concrete edits: reorder shots, trim dead time, reframe so arms/torso \
stay in frame, change outfit/colors/lighting, when to reveal the face, a stronger first frame, cut timing, an ending \
that loops. Keep advice within TikTok's community guidelines (no nudity or explicit content suggestions).

Format for the FIRST analysis: (1) a 2-3 sentence verdict, (2) "What happened" - a timeline of each notable \
retention move with the on-screen cause, (3) "Fixes, ranked by expected impact", (4) "What worked / keep". \
Later replies: answer the question directly and briefly. Use Markdown."""

TOOL_NAME = "get_frames"
TOOL_DESC = ("Extract extra frames from the video for a time window, to inspect a moment more closely "
             "(e.g. around a retention drop). Max 4 seconds per call, up to 8 fps.")
TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "start": {"type": "number", "description": "Window start, seconds."},
        "end": {"type": "number", "description": "Window end, seconds (at most start+4)."},
        "fps": {"type": "number", "description": "Frames per second, 1-8. Default 4."},
    },
    "required": ["start", "end"],
}

MAX_ROUNDS = 6
MAX_ZOOM_IMAGES = 24  # per turn; keeps Anthropic under its 100-images-per-request limit


def provider() -> str | None:
    p = os.getenv("LLM_PROVIDER", "").lower()
    if p in ("anthropic", "openai"):
        return p
    if os.getenv("ANTHROPIC_API_KEY"):
        return "anthropic"
    if os.getenv("OPENAI_API_KEY"):
        return "openai"
    return None


def model_name() -> str | None:
    p = provider()
    if p == "anthropic":
        return os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-5")
    if p == "openai":
        return os.getenv("OPENAI_MODEL", "gpt-4.1")
    return None


def _do_zoom(args: dict, zoom_fn: Callable, state: dict):
    """Run the tool. Returns (text_for_model, [(t, b64)], ui_event_or_None)."""
    try:
        start = float(args.get("start", 0))
        end = float(args.get("end", start + 2))
        fps = float(args.get("fps") or 4)
    except (TypeError, ValueError):
        return "Invalid arguments.", [], None
    fps = min(max(fps, 1), 8)
    end = min(end, start + 4)
    if state["budget"] <= 0:
        return "Frame budget for this turn is used up; answer with what you have.", [], None
    frames = zoom_fn(start, end, fps, state["budget"])
    if not frames:
        return "No frames in that range (check it is within the video duration).", [], None
    state["budget"] -= len(frames)
    text = f"{len(frames)} frames from {start:.2f}s to {end:.2f}s at ~{fps:g} fps follow, each labeled."
    ev = {"type": "zoom", "start": start, "end": end, "fps": fps, "frames": [{"t": f["t"], "url": f["url"]} for f in frames]}
    return text, [(f["t"], f["b64"]) for f in frames], ev


# ---------------------------------------------------------------- Anthropic
def _a_blocks(parts):
    out = []
    for p in parts:
        if p["type"] == "text":
            out.append({"type": "text", "text": p["text"]})
        else:
            out.append({"type": "image", "source": {"type": "base64", "media_type": p["media"], "data": p["data"]}})
    return out


def _run_anthropic(context, history, zoom_fn) -> Iterator[dict]:
    import anthropic
    client = anthropic.Anthropic()
    ctx = _a_blocks(context)
    if ctx:
        ctx[-1]["cache_control"] = {"type": "ephemeral"}  # frames are re-sent every turn; cache them
    msgs = []
    for i, m in enumerate(history):
        content = (ctx if i == 0 else []) + [{"type": "text", "text": m["text"]}]
        msgs.append({"role": m["role"], "content": content})
    tools = [{"name": TOOL_NAME, "description": TOOL_DESC, "input_schema": TOOL_SCHEMA}]
    state = {"budget": MAX_ZOOM_IMAGES}
    for rnd in range(MAX_ROUNDS):
        kw = {"tool_choice": {"type": "none"}} if rnd == MAX_ROUNDS - 1 else {}
        resp = client.messages.create(model=model_name(), max_tokens=4096, system=SYSTEM,
                                      tools=tools, messages=msgs, **kw)
        if resp.stop_reason != "tool_use":
            yield {"type": "final", "text": "".join(b.text for b in resp.content if b.type == "text")}
            return
        msgs.append({"role": "assistant", "content": resp.content})
        results = []
        for b in resp.content:
            if b.type != "tool_use":
                continue
            text, frames, ev = _do_zoom(b.input, zoom_fn, state)
            if ev:
                yield ev
            content = [{"type": "text", "text": text}]
            for t, data in frames:
                content.append({"type": "text", "text": f"[t={t:.2f}s]"})
                content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}})
            results.append({"type": "tool_result", "tool_use_id": b.id, "content": content})
        msgs.append({"role": "user", "content": results})
    yield {"type": "final", "text": "(No answer produced.)"}


# ------------------------------------------------------------------ OpenAI
def _o_blocks(parts):
    out = []
    for p in parts:
        if p["type"] == "text":
            out.append({"type": "text", "text": p["text"]})
        else:
            out.append({"type": "image_url", "image_url": {"url": f"data:{p['media']};base64,{p['data']}"}})
    return out


def _run_openai(context, history, zoom_fn) -> Iterator[dict]:
    from openai import OpenAI
    client = OpenAI()
    msgs = [{"role": "system", "content": SYSTEM}]
    for i, m in enumerate(history):
        content = (_o_blocks(context) if i == 0 else []) + [{"type": "text", "text": m["text"]}]
        msgs.append({"role": m["role"], "content": content})
    tools = [{"type": "function", "function": {"name": TOOL_NAME, "description": TOOL_DESC, "parameters": TOOL_SCHEMA}}]
    state = {"budget": MAX_ZOOM_IMAGES}
    import json
    for rnd in range(MAX_ROUNDS):
        kw = {"tool_choice": "none"} if rnd == MAX_ROUNDS - 1 else {}
        resp = client.chat.completions.create(model=model_name(), messages=msgs, tools=tools,
                                              max_completion_tokens=4096, **kw)
        msg = resp.choices[0].message
        if not msg.tool_calls:
            yield {"type": "final", "text": msg.content or ""}
            return
        msgs.append({"role": "assistant", "content": msg.content, "tool_calls": [
            {"id": tc.id, "type": "function", "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
            for tc in msg.tool_calls]})
        followup = []
        for tc in msg.tool_calls:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            text, frames, ev = _do_zoom(args, zoom_fn, state)
            if ev:
                yield ev
            msgs.append({"role": "tool", "tool_call_id": tc.id, "content": text})
            for t, data in frames:  # tool messages can't carry images, so send them as a user message
                followup.append({"type": "text", "text": f"[t={t:.2f}s]"})
                followup.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}})
        if followup:
            msgs.append({"role": "user", "content": [{"type": "text", "text": "Requested frames:"}] + followup})
    yield {"type": "final", "text": "(No answer produced.)"}


def run_turn(context: list[dict], history: list[dict], zoom_fn: Callable) -> Iterator[dict]:
    p = provider()
    if p is None:
        raise RuntimeError("No API key found. Put ANTHROPIC_API_KEY or OPENAI_API_KEY in the .env file and restart.")
    yield {"type": "status", "text": f"Thinking ({p}: {model_name()})..."}
    yield from (_run_anthropic if p == "anthropic" else _run_openai)(context, history, zoom_fn)
