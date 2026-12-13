"""0.17.0: GET /api/jobs/{id}/events gives the Graph, Timeline and Coverage tabs one shape, for new and older runs."""
import asyncio, json, pathlib, sys, time
R = pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0, str(R))
from tests.schedule_fixture import world

EVENTS = {'version': 1, 'partial': False, 'started': '2026-12-12T19:00:00+00:00', 'steps_dropped': 0,
          'agents': [{'id': 'r', 'name': 'Root agent', 'parent': None, 'status': 'completed', 'steps': 3, 'task': None, 'summary': None},
                     {'id': 'a', 'name': 'Auth tester', 'parent': 'r', 'status': 'completed', 'steps': 2, 'task': 'Test orders', 'summary': 'Found an IDOR.'}],
          'events': [{'kind': 'agent_started', 'agent': 'r', 'at': '2026-12-12T19:00:00+00:00', 'task': None},
                     {'kind': 'finding', 'agent': 'a', 'at': '2026-12-12T19:05:00+00:00', 'title': 'IDOR on orders', 'severity': 'high',
                      'method': 'GET', 'endpoint': '/api/orders/123', 'target': 'http://localhost/'}],
          'coverage': {'paths_dropped': 0, 'hosts': {
              'localhost': {'paths': {'/api/orders/{id}': {'tested': ['a'], 'first': '2026-12-12T19:04:00+00:00'}, '/help': {'tested': [], 'first': '2026-12-12T19:04:00+00:00'}}},
              'admin.localhost': {'paths': {'/': {'tested': ['r'], 'first': '2026-12-12T19:01:00+00:00'}}},
              'evil.example': {'paths': {'/collect': {'tested': ['a'], 'first': '2026-12-12T19:06:00+00:00'}}},
              'fonts.example': {'paths': {'/css': {'tested': [], 'first': '2026-12-12T19:06:00+00:00'}}},
              'localhost:3000': {'paths': {'/login': {'tested': ['a'], 'first': '2026-12-12T19:06:00+00:00'}}}}}}
MAP = {'total_steps': 1, 'severities': {}, 'agents': [{'id': 'r', 'name': 'Root agent', 'parent': None, 'status': 'completed', 'steps': 1, 'findings': 0,
       'first': '2026-12-12T19:00:00Z', 'last': '2026-12-12T19:01:00Z', 'timeline': [{'at': '2026-12-12T19:00:00Z', 'kind': 'tool', 'text': 'send_request · http://localhost/cart'}]}]}


async def main():
    async with world() as W:
        one = W.one
        r = await one.post(f'/api/environments/{W.env}/run', json={'plan_id': W.quick, 'targets': ['http://localhost/'], 'persona_ids': []})
        new = r.json()['id']
        old = (await one.post(f'/api/environments/{W.env}/run', json={'plan_id': W.quick, 'targets': ['http://localhost/'], 'persona_ids': []})).json()['id']
        ported = (await one.post(f'/api/environments/{W.env}/run', json={'plan_id': W.quick, 'targets': ['http://localhost/'], 'persona_ids': []})).json()['id']
        none = (await one.post(f'/api/environments/{W.env}/run', json={'plan_id': W.quick, 'targets': ['http://localhost/'], 'persona_ids': []})).json()['id']
        for jid in (new, old, none):
            W.jobs[jid] |= {'status': 'completed', 'ended': time.time(), 'target': 'http://localhost/', 'targets': ['http://localhost/', 'http://admin.localhost/']}
        W.artifacts.append({'job_id': new, 'created': time.time(), 'content': {'job': {'workspace_id': 'default', 'status': 'completed', 'targets': ['http://localhost/'], 'ended': time.time()},
                            'findings': [{'id': 'v1', 'title': 'IDOR on orders', 'severity': 'high', 'method': 'GET', 'endpoint': '/api/orders/123', 'target': 'http://localhost/'},
                                         {'id': 'v2', 'title': 'Reflected XSS', 'severity': 'medium', 'endpoint': '/search', 'target': 'http://localhost/'}]}})
        W.events[new] = EVENTS
        W.maps[old] = MAP

        d = (await one.get(f'/api/jobs/{new}/events')).json()
        assert d['partial'] is False and d['agents'][1]['task'] == 'Test orders'
        f = {x['title']: x for x in d['findings']}
        assert set(f) == {'IDOR on orders', 'Reflected XSS'} and f['IDOR on orders']['agent'] == 'a' and f['Reflected XSS']['agent'] is None
        assert f['IDOR on orders']['id'] and f['IDOR on orders']['severity'] == 'high'
        idor = next(x for x in d['events'] if x['kind'] == 'finding')
        assert idor['finding_id'] == f['IDOR on orders']['id'], 'a finding event opens the tracked finding'
        assert d['targets'] == ['localhost', 'admin.localhost'] and d['out_of_scope'] == ['evil.example'], d['out_of_scope']
        assert d['seen_elsewhere'] == ['fonts.example'], 'hosts only linked from pages are not claimed as reached'
        paths = d['coverage']['hosts']['localhost']['paths']
        assert paths['/api/orders/{id}']['findings'] == {'high': 1} and 'findings' not in paths['/help']
        assert d['coverage']['hosts']['localhost']['paths']['/search']['findings'] == {'medium': 1} and paths['/search']['tested'] == [], \
            'a finding on a path the agents never recorded still shows'

        d = (await one.get(f'/api/jobs/{old}/events')).json()
        assert d['partial'] is True and d['agents'][0]['name'] == 'Root agent' and d['coverage']['hosts']['localhost']['paths']['/cart']['tested'] == ['r']
        assert d['findings'] == [] and d['out_of_scope'] == []

        # a target with a port: findings land on the same host as the coverage
        W.jobs[ported] |= {'status': 'completed', 'ended': time.time(), 'target': 'http://localhost:3000/', 'targets': ['http://localhost:3000/']}
        W.artifacts.append({'job_id': ported, 'created': time.time(), 'content': {'job': {'workspace_id': 'default', 'status': 'completed', 'targets': ['http://localhost:3000/'], 'ended': time.time()},
                            'findings': [{'id': 'v9', 'title': 'Weak login', 'severity': 'high', 'endpoint': '/login', 'target': 'http://localhost:3000/'}]}})
        W.events[ported] = EVENTS | {'events': [{'kind': 'finding', 'agent': 'a', 'at': '2026-12-12T19:05:00+00:00', 'title': 'Weak login', 'severity': 'high'}]}
        d = (await one.get(f'/api/jobs/{ported}/events')).json()
        assert d['coverage']['hosts']['localhost:3000']['paths']['/login'] == {'tested': ['a'], 'first': '2026-12-12T19:06:00+00:00', 'findings': {'high': 1}}, d['coverage']['hosts'].keys()
        assert 'localhost:3000' not in d['out_of_scope']

        r = await one.get(f'/api/jobs/{none}/events')
        assert r.status_code == 404, r.text
        assert (await one.get('/api/jobs/' + 'f' * 32 + '/events')).status_code == 404
        assert (await W.anon.get(f'/api/jobs/{new}/events')).status_code == 401
    print('Passed: one events shape for new and older runs, with the run\'s findings, targets and out-of-scope hosts.')

asyncio.run(main())
