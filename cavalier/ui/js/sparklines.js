/*
 * Cavalier Live Telemetry Sparklines (v31, REQ-20)
 *
 * A tiny honest rolling ring buffer + crisp inline SVG micro-sparklines. Zero libraries.
 *
 * Data honesty: samples are only ever pushed by app.js when a real /api/fleet/vitals or
 * /api/system payload arrives through the F0 Telemetry Store. Nothing here invents history:
 *   0 samples  -> renders nothing
 *   1 sample   -> a subtle flat baseline with a single dot (no fabricated line)
 *   2+ samples -> smooth polyline + soft gradient fill
 * Colors come from theme CSS vars (currentColor on .spark), so all three dark-glass themes recolor live.
 */

export const SPARK_CAPACITY = 36;
export const SPARK_W = 76;
export const SPARK_H = 20;

/* Samples that land within this window of the previous one replace it (two pollers can
 * deliver the same reading back to back); they never add a fake extra point. */
const COALESCE_MS = 1500;

export function createSparkStore(capacity = SPARK_CAPACITY) {
  const cap = Math.max(2, Math.floor(capacity) || SPARK_CAPACITY);
  const series = new Map();
  return {
    capacity: cap,
    push(key, value, at = Date.now()) {
      const v = typeof value === "number" ? value : Number(value);
      if (!key || value === null || value === undefined || value === "" || !Number.isFinite(v)) return false;
      let arr = series.get(key);
      if (!arr) { arr = []; series.set(key, arr); }
      const last = arr[arr.length - 1];
      if (last && at - last.t < COALESCE_MS) {
        last.v = v;
        last.t = at;
        return true;
      }
      arr.push({ v, t: at });
      if (arr.length > cap) arr.splice(0, arr.length - cap);
      return true;
    },
    values(key) {
      const arr = series.get(key);
      return arr ? arr.map((s) => s.v) : [];
    },
    count(key) {
      const arr = series.get(key);
      return arr ? arr.length : 0;
    },
    last(key) {
      const arr = series.get(key);
      return arr && arr.length ? arr[arr.length - 1].v : null;
    },
    keys() { return Array.from(series.keys()); },
    clear(key) {
      if (key === undefined) series.clear();
      else series.delete(key);
    },
  };
}

function escAttr(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/* Deterministic gradient id per series key so re-renders produce identical markup
 * (lets the 2D Fleet patcher skip unchanged sparklines). */
function gradId(key) {
  let h = 2166136261;
  const s = String(key || "spark");
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return `spk-${(h >>> 0).toString(36)}`;
}

function fmt(n) {
  return (Math.round(n * 100) / 100).toString();
}

/**
 * Render a micro-sparkline as an SVG string.
 * opts: { key, width, height, minSpan, floor, ceil, unit, label, tone }
 *   minSpan: minimum vertical range (so a 1% wiggle does not look like a cliff)
 *   floor / ceil: optional hard domain clamps (e.g. 0..100 for percentages)
 *   tone: "" | "amber" | "crimson" | "npu" (CSS modifier class)
 */
export function sparklineSvg(values, opts = {}) {
  const vals = (Array.isArray(values) ? values : []).filter((v) => Number.isFinite(v));
  if (!vals.length) return "";
  const W = opts.width || SPARK_W;
  const H = opts.height || SPARK_H;
  const pad = 2.5;
  const unit = opts.unit || "";
  const label = opts.label || "trend";
  const toneCls = opts.tone ? ` is-${String(opts.tone).replace(/[^a-z-]/g, "")}` : "";
  const lastV = vals[vals.length - 1];
  const title = vals.length === 1
    ? `${label}: 1 live sample (${fmt(lastV)}${unit}), trend builds as readings arrive`
    : `${label}: last ${vals.length} live samples, min ${fmt(Math.min(...vals))}${unit}, max ${fmt(Math.max(...vals))}${unit}`;

  if (vals.length === 1) {
    const y = H - pad - 1;
    return `<svg class="spark is-seed${toneCls}" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="${escAttr(title)}"><title>${escAttr(title)}</title>`
      + `<line class="spark-base" x1="${pad}" y1="${fmt(y)}" x2="${W - pad}" y2="${fmt(y)}"/>`
      + `<circle class="spark-dot" cx="${W - pad}" cy="${fmt(y)}" r="1.9"/></svg>`;
  }

  let lo = Math.min(...vals);
  let hi = Math.max(...vals);
  const minSpan = Number.isFinite(opts.minSpan) ? opts.minSpan : 0;
  if (hi - lo < minSpan) {
    const mid = (hi + lo) / 2;
    lo = mid - minSpan / 2;
    hi = mid + minSpan / 2;
  }
  if (Number.isFinite(opts.floor) && lo < opts.floor) { hi += opts.floor - lo; lo = opts.floor; }
  if (Number.isFinite(opts.ceil) && hi > opts.ceil) { lo = Math.max(Number.isFinite(opts.floor) ? opts.floor : -Infinity, lo - (hi - opts.ceil)); hi = opts.ceil; }
  if (hi - lo < 1e-9) { hi = lo + 1; }

  const cap = opts.capacity || SPARK_CAPACITY;
  const n = vals.length;
  /* Fixed x step against the ring capacity, right aligned: the line grows in from the right
   * as real samples accumulate instead of stretching a few points across the whole width. */
  const step = (W - pad * 2) / Math.max(1, cap - 1);
  const x0 = W - pad - step * (n - 1);
  const pts = vals.map((v, i) => {
    const x = x0 + step * i;
    const y = pad + (1 - (v - lo) / (hi - lo)) * (H - pad * 2);
    return [x, y];
  });
  const line = pts.map(([x, y]) => `${fmt(x)},${fmt(y)}`).join(" ");
  const area = `${fmt(pts[0][0])},${H} ${line} ${fmt(pts[n - 1][0])},${H}`;
  const gid = gradId(opts.key || label);
  const [lx, ly] = pts[n - 1];
  return `<svg class="spark${toneCls}" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="${escAttr(title)}"><title>${escAttr(title)}</title>`
    + `<defs><linearGradient id="${gid}" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" class="spark-stop-a"/><stop offset="100%" class="spark-stop-b"/></linearGradient></defs>`
    + `<polygon class="spark-area" points="${area}" fill="url(#${gid})"/>`
    + `<polyline class="spark-line" points="${line}"/>`
    + `<circle class="spark-dot" cx="${fmt(lx)}" cy="${fmt(ly)}" r="1.9"/></svg>`;
}

/* Wrap in a slot span. Always returns the slot (even empty) so row layouts stay stable. */
export function sparkSlot(store, key, opts = {}) {
  const svg = store ? sparklineSvg(store.values(key), { capacity: store.capacity, key, ...opts }) : "";
  return `<span class="spark-slot" data-spark="${escAttr(key)}">${svg}</span>`;
}
