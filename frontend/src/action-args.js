// 0.20.1: reads what a model sends to a page action, in the shapes models actually use. No imports, so Node tests run it.

// A propose_page_action call: its arguments are meant to be in `args`, but models also put them beside the action name,
// or send `args` as JSON text.
export function actionArgs(call) {
  let a = call?.args;
  if (typeof a === 'string') { try { a = JSON.parse(a); } catch { a = undefined; } }
  if (a && typeof a === 'object' && Object.keys(a).length) return a;
  return Object.fromEntries(Object.entries(call || {}).filter(([k]) => !['name', 'why', 'args'].includes(k)));
}

const ID = /^\s*F?\s*[-_ ]?\s*(\d{1,4})\s*$/i;
export function reportId(v) {
  const m = String(v ?? '').match(ID);
  return m ? 'F-' + Number(m[1]) : '';
}

// The agent's word for an outcome, as one of the Console's statuses; anything else is returned as is (and later skipped).
export function findingStatus(v) {
  const s = String(v ?? '').toLowerCase().replace(/[_-]+/g, ' ').replace(/\s+/g, ' ').trim();
  if (!s) return '';
  if (s.includes('false positive')) return 'false_positive';
  if (s.includes('accept')) return 'accepted';
  if (/^(not fixed|still open|open|reopen|needs (a )?decision|could not reproduce|cannot reproduce|in progress|todo)\b/.test(s)) return 'open';
  if (/^(fixed|resolved|done|fixed and verified)\b/.test(s)) return 'fixed';
  return s.replace(/ /g, '_');
}

// Plain text such as "F-3 | fixed | what changed", or "F-5 — Fixed" followed by paragraphs that become the note.
function fromText(text) {
  const out = [];
  for (const line of String(text).split(/\r?\n/)) {
    const head = line.match(/^\W*(F\s?-?\s?\d{1,4})\b\W*(.*)$/i);
    if (head) {
      const parts = head[2].split(/\s*(?:\||—|–|:|\s-\s)\s*/).map(x => x.replace(/^\**|\**$/g, '').trim()).filter(Boolean);
      out.push({id: head[1], status: parts[0] || '', note: parts.slice(1).join(' — ')});
    } else if (out.length && line.trim()) {
      const last = out[out.length - 1];
      last.note = (last.note ? last.note + ' ' : '') + line.trim();
    }
  }
  return out;
}

// The finding updates in an action's arguments, as [{id:'F-3', status:'fixed', note:'...'}]. Models name things their own
// way ("verdicts", finding_id, verdict, a map by ID, lines of text), so F-IDs and statuses are found by value, under any
// key, at any depth. Only entries with a report ID and a status are kept; a later entry for the same ID wins.
const ID_KEY = /^(id|ref|report_?id|finding(_?id)?|key)$/i;
const STATUS_KEY = /status|verdict|outcome|state|decision|result|resolution/i;
const NOTE_KEY = /note|reason|comment|detail|summary|explanation|why|text|description|message/i;

function fromObject(o, id) {
  let status = '', note = '';
  for (const [k, v] of Object.entries(o)) {
    if (v === null || typeof v === 'object') continue;
    if (!id && ID_KEY.test(k) && reportId(v)) id = reportId(v);
    else if (!status && STATUS_KEY.test(k)) status = String(v);
    else if (!note && NOTE_KEY.test(k)) note = String(v);
  }
  if (!id) return null;
  if (!status) for (const v of Object.values(o)) if (typeof v === 'string' && /^(fixed|open|accepted|false.positive)/i.test(v.trim())) { status = v; break; }
  return {id, status, note};
}

function walk(v, out, depth) {
  if (depth > 6 || v == null) return;
  if (typeof v === 'string') {
    const s = v.trim();
    if (/^[[{]/.test(s)) { try { return walk(JSON.parse(s), out, depth + 1); } catch { /* text */ } }
    out.push(...fromText(s));
    return;
  }
  if (Array.isArray(v)) { for (const x of v) walk(x, out, depth + 1); return; }
  if (typeof v !== 'object') return;
  const own = fromObject(v);
  if (own) { out.push(own); return; }
  for (const [k, x] of Object.entries(v)) {
    const id = reportId(k);
    if (id && typeof x === 'string') {
      const [status, ...rest] = x.split(/\s*(?:\||—|–|:|\s-\s)\s*/);
      out.push({id, status, note: rest.join(' — ')});
    } else if (id && x && typeof x === 'object' && !Array.isArray(x)) {
      out.push(fromObject(x, id));
    } else walk(x, out, depth + 1);
  }
}

export function findingUpdates(a) {
  const out = [];
  walk(a, out, 0);
  const byId = new Map();
  for (const x of out) {
    const u = {id: x.id, status: findingStatus(x.status), note: String(x.note ?? '').trim()};
    if (u.id && u.status) byId.set(u.id, u);
  }
  return [...byId.values()];
}
