// Looks up the part / storage location in the PartsBox API (key stays in this browser) and opens the label page in printlog.
const API = "https://api.partsbox.com/api/1/";

async function call(key, op, body) {
  const r = await fetch(API + op, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: "APIKey " + key },
    body: JSON.stringify(body),
  });
  if (!r.ok) return null;
  const j = await r.json().catch(() => null);
  return j && j.data ? j.data : null;
}

async function locationOf(key, part) {
  const sums = new Map();
  for (const s of part["part/stock"] || []) {
    if (s["stock/status"]) continue; // ordered / reserved, not on hand
    sums.set(s["stock/storage-id"], (sums.get(s["stock/storage-id"]) || 0) + (s["stock/quantity"] || 0));
  }
  const where = [...sums].filter(([, q]) => q > 0).sort((a, b) => b[1] - a[1]);
  if (!where.length) return "";
  const st = await call(key, "storage/get", { "storage/id": where[0][0] });
  const name = (st && st["storage/name"]) || "";
  return where.length > 1 ? name + " +" + (where.length - 1) : name;
}

async function resolve(key, id) {
  const q = { id };
  if (!key) return q;
  try {
    const part = await call(key, "part/get", { "part/id": id });
    if (part) {
      q.n = part["part/name"] || "";
      q.d = part["part/description"] || "";
      q.f = part["part/footprint"] || "";
      q.l = await locationOf(key, part);
      return q;
    }
    const st = await call(key, "storage/get", { "storage/id": id });
    if (st) {
      q.n = st["storage/name"] || "";
      q.d = st["storage/description"] || st["storage/comments"] || "";
    }
  } catch (e) { /* label page lets you fill in the fields by hand */ }
  return q;
}

chrome.runtime.onMessage.addListener((msg) => {
  if (!msg || msg.type !== "label") return;
  (async () => {
    const { printlogUrl } = await chrome.storage.sync.get("printlogUrl");
    const { apiKey } = await chrome.storage.local.get("apiKey");
    if (!printlogUrl) { chrome.runtime.openOptionsPage(); return; }
    const q = await resolve(apiKey, msg.id);
    q.s = msg.size;
    const base = printlogUrl.replace(/\/+$/, "") + "/";
    chrome.tabs.create({ url: base + "partsbox/label?" + new URLSearchParams(q) });
  })();
});
