// Parses a pasted TikTok Studio analytics block into form fields.
function parseTikTokPaste(text) {
  const out = { stats: {}, retention: [], title: "" };
  const num = (s) => s.replace(/,/g, "");
  const grab = (re) => { const m = text.match(re); return m ? num(m[1]) : ""; };
  const N = "([\\d][\\d,]*\\.?\\d*\\s?[KkMm]?)";

  const map = {
    views: new RegExp("^\\s*[-*•]?\\s*Views\\s*[:\\-]\\s*" + N, "im"),
    likes: new RegExp("^\\s*[-*•]?\\s*Likes\\s*[:\\-]\\s*" + N, "im"),
    comments: new RegExp("^\\s*[-*•]?\\s*Comments\\s*[:\\-]\\s*" + N, "im"),
    shares: new RegExp("^\\s*[-*•]?\\s*Shares\\s*[:\\-]\\s*" + N, "im"),
    saves: new RegExp("^\\s*[-*•]?\\s*Saves\\s*[:\\-]\\s*" + N, "im"),
    new_followers: new RegExp("^\\s*[-*•]?\\s*New followers\\s*[:\\-]\\s*" + N, "im"),
    avg_watch_time: new RegExp("^\\s*[-*•]?\\s*Average watch time\\s*[:\\-]\\s*([\\d.]+)", "im"),
    full_watch_pct: new RegExp("^\\s*[-*•]?\\s*Watched full video\\s*[:\\-]\\s*([\\d.]+)\\s*%", "im"),
  };
  for (const [k, re] of Object.entries(map)) {
    const v = grab(re);
    if (v) out.stats[k] = v.trim();
  }

  // retention curve: lines like "3s 28%" or "0:03 28%"
  const pts = [];
  for (const line of text.split(/\r?\n/)) {
    const m = line.match(/^\s*[-*•]?\s*(?:(\d+):)?(\d+(?:\.\d+)?)\s*s?\s+(\d+(?:\.\d+)?)\s*%\s*$/);
    if (m) pts.push(`${(m[1] ? +m[1] * 60 : 0) + +m[2]}s ${m[3]}%`);
  }
  out.retention = pts;

  // title: first line if it isn't a "Key: value" or bullet line, e.g. "Video 1 — 9:01 PM"
  const first = (text.split(/\r?\n/).find((l) => l.trim()) || "").trim();
  if (first && !/^[-*•]/.test(first) && !/^[A-Za-z ]+:\s*\S/.test(first) && !/^\d+s\s/.test(first)) {
    out.title = first.split(/\s[—–-]\s/)[0].trim();
  }
  return out;
}
if (typeof module !== "undefined") module.exports = { parseTikTokPaste };
