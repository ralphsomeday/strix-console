// 0.21.0: how an assessment started (by hand, by a schedule, from CI, by Claude), and the Assessments list's filter and grouping
// by it. No imports, so Node tests run it (test_assessment_source).

export const SOURCES = ['manual', 'schedule', 'ci', 'claude'];
export const SOURCE_LABEL = {manual: 'Manual', schedule: 'Scheduled', ci: 'CI', claude: 'Claude'};
export const SOURCE_TAG = {manual: 'Manual', schedule: 'Schedule', ci: 'CI', claude: 'Claude'};
export const SOURCE_EMPTY = {manual: 'No manual assessments here.', schedule: 'No scheduled assessments here yet.', ci: 'No CI assessments here yet.', claude: 'No assessments started by Claude here yet.'};

// Runs from before schedules (0.15.0) have no trigger, and an unknown kind is treated as manual.
export function sourceOf(job) {
  const k = job?.trigger?.kind;
  return SOURCES.includes(k) ? k : 'manual';
}

export function sourceCounts(jobs) {
  const out = {all: jobs.length, manual: 0, schedule: 0, ci: 0, claude: 0};
  for (const j of jobs) out[sourceOf(j)]++;
  return out;
}

export function bySource(jobs, source) {
  return SOURCES.includes(source) ? jobs.filter(j => sourceOf(j) === source) : jobs;
}

// Manual, Scheduled, CI, Claude in that order, the list's order inside each; empty groups are left out.
export function groupBySource(jobs) {
  return SOURCES.map(id => ({id, label: SOURCE_LABEL[id], jobs: jobs.filter(j => sourceOf(j) === id)})).filter(g => g.jobs.length);
}

// The view lives in the address: ?source=manual|schedule|ci|claude and ?group=source. Defaults stay out of the address.
export function readView(search) {
  const q = new URLSearchParams(search || '');
  const source = q.get('source');
  return {source: SOURCES.includes(source) ? source : 'all', grouped: q.get('group') === 'source'};
}

export function viewSearch(search, change) {
  const q = new URLSearchParams(search || '');
  const v = {...readView(search), ...change};
  q.delete('source'); q.delete('group');
  if (SOURCES.includes(v.source)) q.set('source', v.source);
  if (v.grouped) q.set('group', 'source');
  const s = q.toString();
  return s ? '?' + s : '';
}
