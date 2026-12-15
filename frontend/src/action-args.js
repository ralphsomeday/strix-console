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

// The finding updates in an action's arguments, as [{id:'F-3', status:'fixed', note:'...'}]. Only entries with a report
// ID and a status are kept.
export function findingUpdates(a) {
  let u = Array.isArray(a) || typeof a === 'string' ? a : a?.updates ?? a?.findings ?? a?.items ?? a?.results;
  if (typeof u === 'string') {
    try { const parsed = JSON.parse(u); return findingUpdates(Array.isArray(parsed) ? parsed : {updates: parsed?.updates ?? parsed}); }
    catch { u = fromText(u); }
  }
  if (u && typeof u === 'object' && !Array.isArray(u)) {
    u = 'id' in u || 'report_id' in u ? [u] : Object.entries(u).map(([k, v]) => ({id: k, ...(typeof v === 'string' ? {status: v} : v)}));
  }
  if (!Array.isArray(u)) return [];
  return u.filter(x => x && typeof x === 'object').map(x => ({
    id: reportId(x.id ?? x.report_id ?? x.finding ?? x.ref),
    status: findingStatus(x.status ?? x.outcome ?? x.state),
    note: String(x.note ?? x.notes ?? x.reason ?? x.comment ?? '').trim(),
  })).filter(x => x.id && x.status);
}
