"""Parse a typed retention curve and find the steepest drops."""
import re

_PAIR = re.compile(
    r"^\s*(?:(\d+):)?(\d+(?:\.\d+)?)\s*s?\s*(?:[:=\-\u2013>]|\s)\s*(\d+(?:\.\d+)?)\s*%?\s*$"
)


def parse_points(text: str) -> list[list[float]]:
    """Accepts lines/commas like '3s 61%', '0:03 61', '3: 61', '3=61'. Returns [[sec, pct], ...] sorted."""
    pts = {}
    for chunk in re.split(r"[\n,;]+", text or ""):
        m = _PAIR.match(chunk)
        if not m:
            continue
        mins, secs, pct = m.groups()
        t = (int(mins) * 60 if mins else 0) + float(secs)
        pct = float(pct)
        if 0 <= pct <= 100:
            pts[round(t, 2)] = pct
    return [[t, p] for t, p in sorted(pts.items())]


def analyze(points: list[list[float]], top: int = 3) -> list[dict]:
    """Steepest drops between consecutive points, ranked by pct-points lost per second."""
    segs = []
    for (t0, p0), (t1, p1) in zip(points, points[1:]):
        dt = t1 - t0
        if dt <= 0:
            continue
        segs.append({"t0": t0, "t1": t1, "delta": round(p1 - p0, 1), "rate": round((p1 - p0) / dt, 1)})
    segs = [s for s in segs if s["delta"] < 0]
    segs.sort(key=lambda s: s["rate"])
    return segs[:top]


def to_markdown(points: list[list[float]]) -> str:
    if len(points) < 2:
        return ""
    rows = ["| time (s) | retention % | change vs previous |", "|---|---|---|"]
    prev = None
    for t, p in points:
        rows.append(f"| {t:g} | {p:g} | {'' if prev is None else f'{p - prev:+.1f}'} |")
        prev = p
    return "\n".join(rows)
