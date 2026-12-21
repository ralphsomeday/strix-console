// 0.26.0: the Overview's charts as pure data, drawn as plain SVG by overview-charts.jsx (tested from Python via node).
export const LEVELS = ['critical', 'high', 'medium', 'low', 'info'];
const r1 = v => Math.round(v * 10) / 10;
export const totalOf = p => p ? LEVELS.reduce((n, k) => n + (p[k] || 0), 0) : 0;

// The last `days` days of the trend (days + 1 points), never more than there is.
export function rangePoints(trend, days) {
  return Array.isArray(trend) ? trend.slice(-(days + 1)) : [];
}

// Stacked areas of open findings by severity, critical at the bottom: one closed path per level that has findings.
export function stack(points, w, h) {
  const pts = points.length === 1 ? [points[0], points[0]] : points;
  const max = pts.reduce((m, p) => Math.max(m, totalOf(p)), 0);
  if (!pts.length || !max) return { max: 0, layers: [] };
  const x = i => r1(i / (pts.length - 1) * w), y = v => r1(h - v / max * h);
  const below = pts.map(() => 0), layers = [];
  for (const level of LEVELS) {
    if (!pts.some(p => p[level] > 0)) continue;
    const top = pts.map((p, i) => below[i] + (p[level] || 0));
    const d = 'M' + top.map((v, i) => x(i) + ',' + y(v)).join('L') + 'L' + below.map((v, i) => x(i) + ',' + y(v)).reverse().join('L') + 'Z';
    layers.push({ level, d });
    top.forEach((v, i) => { below[i] = v });
  }
  return { max, layers };
}

// Open now against before (30 days ago): down is safer.
export function change(now, before) {
  const n = totalOf(now);
  if (!before) return { now: n, before: null, delta: null, dir: 'same' };
  const b = totalOf(before), delta = n - b;
  return { now: n, before: b, delta, dir: delta < 0 ? 'down' : delta > 0 ? 'up' : 'same' };
}

// What each finished test of an environment found, oldest to newest, as a small line inside w x h (2px padding).
export function testLine(tests, w, h) {
  const values = (tests || []).map(t => t.total || 0);
  if (!values.length) return { values, points: [] };
  const max = Math.max(1, ...values), pad = 2;
  const x = i => values.length === 1 ? r1(w / 2) : r1(pad + i * (w - 2 * pad) / (values.length - 1));
  return { values, points: values.map((v, i) => [x(i), r1(pad + (1 - v / max) * (h - 2 * pad))]) };
}

// One bar per day with runs, oldest on the left and today on the right; the most expensive day is full height.
export function spendBars(byDay, days, w, h) {
  const kept = (byDay || []).filter(d => d.day >= 0 && d.day < days);
  const max = kept.reduce((m, d) => Math.max(m, d.cost_usd || 0), 0), slot = w / days, gap = Math.min(1, slot * .15);
  return kept.map(d => ({ day: d.day, cost: d.cost_usd || 0, runs: d.runs || 0, x: r1((days - 1 - d.day) * slot + gap),
    width: r1(slot - 2 * gap), height: Math.max(1, max ? r1((d.cost_usd || 0) / max * h) : 1) })).sort((a, b) => a.x - b.x);
}

// The point under a pointer at x in a chart w wide with n points.
export function nearest(n, x, w) {
  if (n <= 1 || !w) return 0;
  return Math.min(n - 1, Math.max(0, Math.round(x / w * (n - 1))));
}
