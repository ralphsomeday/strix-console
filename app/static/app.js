let csrf = '', selected = null, ready = false;
const $ = id => document.getElementById(id);
function notice(text) { $('notice').textContent = text; $('notice').hidden = !text; }
async function api(path, options = {}) {
  const headers = {'Content-Type':'application/json', ...(options.method ? {'X-CSRF-Token':csrf} : {})};
  const response = await fetch(path, {...options, headers, credentials:'same-origin'});
  if (!response.ok) {
    if (response.status === 401) {
      $('console').hidden = true; $('signin').hidden = false; $('logout').hidden = true;
      document.querySelectorAll('a[href="#new-assessment"]').forEach(a => a.href = '/login');
    }
    let data; try { data = await response.json(); } catch { data = {}; }
    throw new Error(typeof data.detail === 'string' ? data.detail : 'Request could not be completed');
  }
  return response.json();
}
async function list() {
  const jobs = await api('/api/jobs');
  $('jobs').replaceChildren();
  $('metric-total').textContent = jobs.length;
  $('nav-count').textContent = jobs.length;
  $('metric-active').textContent = jobs.filter(j => ['queued','running'].includes(j.status)).length;
  $('metric-complete').textContent = jobs.filter(j => j.status === 'completed').length;
  if (!jobs.length) {
    const empty = document.createElement('div'); empty.className = 'empty-state';
    const icon = document.createElement('span'); icon.className = 'empty-icon'; icon.textContent = '⌕';
    const title = document.createElement('h3'); title.textContent = 'Your next insight starts here.';
    const copy = document.createElement('p'); copy.textContent = 'Start an assessment to see its progress and report.';
    empty.append(icon,title,copy); $('jobs').append(empty);
  }
  for (const job of jobs) {
    const b = document.createElement('button'); const title = document.createElement('span'); const sub = document.createElement('small');
    title.className = 'job-target'; title.textContent = job.target; sub.textContent = `${job.status} · ${job.mode} · ${new Date(job.created * 1000).toLocaleString()}`;
    const copy = document.createElement('span'); copy.className = 'job-copy'; copy.append(title,sub);
    const badge = document.createElement('span'); badge.className = 'status-badge'; badge.dataset.state = job.status; badge.textContent = job.status;
    b.append(copy,badge); b.setAttribute('aria-label',`${job.target}: ${job.status}`); b.onclick = () => show(job.id).catch(e => notice(e.message)); $('jobs').append(b);
  }
}
async function show(id) {
  selected = id; const job = await api(`/api/jobs/${encodeURIComponent(id)}`);
  $('detail').hidden = false; $('job-state').textContent = job.status.toUpperCase(); $('job-target').textContent = job.target;
  $('job-message').textContent = job.detail || ''; $('log').textContent = job.log || 'Waiting for worker output…';
  $('cancel').hidden = !['queued','running'].includes(job.status);
  $('download').hidden = job.status !== 'completed'; $('download').href = `/api/jobs/${encodeURIComponent(id)}/report`;
}
$('launch').onsubmit = async event => {
  event.preventDefault(); $('start').disabled = true;
  try {
    const job = await api('/api/jobs', {method:'POST', body:JSON.stringify({target:$('target').value, mode:$('mode').value,
      budget_usd:Number($('budget').value), timeout_minutes:Number($('timeout').value), repository:$('repository').value || null, authorized:$('authorized').checked})});
    await list(); await show(job.id);
  } catch (e) { notice(e.message); } finally { $('start').disabled = !ready; }
};
$('refresh').onclick = () => list().catch(e => notice(e.message));
$('cancel').onclick = async () => { try { await api(`/api/jobs/${selected}/cancel`, {method:'POST'}); await show(selected); await list(); } catch(e) { notice(e.message); } };
$('logout').onclick = async () => { try { await api('/logout', {method:'POST'}); location.assign('/'); } catch(e) { notice(e.message); } };
(async () => {
  try {
    const user = await api('/api/me'); csrf = user.csrf; ready = user.ready;
    $('console').hidden = false; $('logout').hidden = user.subject === 'local-ui-demo'; $('start').disabled = !ready;
    $('metric-engine').textContent = user.fixture ? 'Test fixture' : (ready ? 'Ready' : 'Setup needed');
    $('engine-caption').textContent = user.fixture ? 'No AI scans performed' : (ready ? 'Connected to private worker' : 'Connect an LLM provider');
    $('budget').max = user.max_budget_usd; $('scope').textContent = `Allowed targets: ${user.allowed_hosts.join(', ') || 'none configured'}`;
    if (user.fixture) notice(user.subject === 'local-ui-demo' ? 'INTERACTIVE UI DEMO — progress and reports are simulated. No target is contacted, no AI scan runs, and no money is spent.' : 'INTEGRATION TEST FIXTURE — scans on this instance do not perform an AI security assessment.');
    else if (!ready) notice('Connect an LLM provider and a dedicated API key to enable real assessments.');
    $('github').hidden = !user.github_ready || user.github_connected;
    if (!user.github_ready) $('github-status').textContent = 'GitHub App connection is not configured.';
    else if (user.github_connected) {
      const repos = await api('/api/github/repositories');
      for (const repo of repos) { const opt=document.createElement('option'); opt.value=repo.url; opt.textContent=repo.name + (repo.private ? ' · private' : ''); $('repository').append(opt); }
      $('github-status').textContent = 'Connected with read-only repository access.';
    }
    await list();
    setInterval(async () => { try { await list(); if (selected) await show(selected); } catch {} }, 3000);
  } catch (e) { if (!$('signin').hidden) return; notice(e.message); }
})();
