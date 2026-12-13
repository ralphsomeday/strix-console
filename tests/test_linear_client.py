import asyncio, json, sys
from pathlib import Path
from unittest.mock import patch
import httpx
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import linear, slack
from app.integrations import IntegrationError

real = httpx.AsyncClient
seen, reply = [], {}


def remote(req):
    seen.append(req)
    if reply.get('raise'):
        raise httpx.ConnectError('down', request=req)
    return httpx.Response(reply.get('status', 200), **({'json': reply['json']} if 'json' in reply else {'text': reply.get('text', 'ok')}))


def mock(*a, **kw):
    kw['transport'] = httpx.MockTransport(remote)
    return real(*a, **kw)


async def fails(coro, lasting=None, rejected=None):
    try:
        await coro
    except IntegrationError as e:
        assert lasting is None or e.lasting == lasting, (str(e), e.lasting)
        assert rejected is None or e.rejected == rejected, (str(e), e.rejected)
        return str(e)
    raise AssertionError('no error')


async def main():
    with patch('app.linear.httpx.AsyncClient', mock), patch('app.slack.httpx.AsyncClient', mock):
        reply.update(json={'data': {'teams': {'nodes': [{'id': 't1', 'key': 'ENG', 'name': 'Engineering'}]}}})
        assert await linear.teams('lin_api_x') == [{'id': 't1', 'key': 'ENG', 'name': 'Engineering'}]
        r = seen[-1]
        assert str(r.url) == 'https://api.linear.app/graphql' and r.headers['Authorization'] == 'lin_api_x' and r.method == 'POST'

        reply.update(json={'data': {'team': {'states': {'nodes': [
            {'id': 's3', 'type': 'completed', 'position': 5}, {'id': 's2', 'type': 'completed', 'position': 3},
            {'id': 's1', 'type': 'unstarted', 'position': 1}, {'id': 's4', 'type': 'canceled', 'position': 7}, {'id': 's0', 'type': 'backlog', 'position': 0}]},
            'labels': {'nodes': [{'id': 'l1', 'name': 'security'}]}}}})
        assert await linear.team_setup('k', 't1') == {'done_state_id': 's2', 'canceled_state_id': 's4', 'todo_state_id': 's1',
                                                      'labels': [{'id': 'l1', 'name': 'security'}]}

        reply.update(json={'data': {'issueCreate': {'success': True, 'issue': {'id': 'i1', 'identifier': 'ENG-412', 'url': 'https://linear.app/x/issue/ENG-412', 'state': {'type': 'unstarted'}}}}})
        got = await linear.create_issue('k', 't1', '[Strix] T', 'body', 2)
        assert got == {'id': 'i1', 'identifier': 'ENG-412', 'url': 'https://linear.app/x/issue/ENG-412', 'state_type': 'unstarted'}
        inp = json.loads(seen[-1].content)['variables']['input']
        assert inp['teamId'] == 't1' and inp['priority'] == 2 and inp['title'] == '[Strix] T' and 'labelIds' not in inp
        await linear.create_issue('k', 't1', 'T', 'b', 1, 'l1')
        assert json.loads(seen[-1].content)['variables']['input']['labelIds'] == ['l1']

        reply.update(json={'data': {'commentCreate': {'success': True}}})
        await linear.comment('k', 'i1', 'Seen again')
        assert json.loads(seen[-1].content)['variables']['input'] == {'issueId': 'i1', 'body': 'Seen again'}
        reply.update(json={'data': {'issueUpdate': {'success': True}}})
        await linear.set_state('k', 'i1', 's2')
        assert json.loads(seen[-1].content)['variables'] == {'id': 'i1', 'input': {'stateId': 's2'}}
        reply.update(json={'data': {'webhookCreate': {'success': True, 'webhook': {'id': 'w1'}}}})
        assert await linear.create_webhook('k', 't1', 'https://c/api/integrations/linear/webhook/ws', 'sec') == 'w1'
        inp = json.loads(seen[-1].content)['variables']['input']
        assert inp == {'url': 'https://c/api/integrations/linear/webhook/ws', 'teamId': 't1', 'resourceTypes': ['Issue'], 'secret': 'sec'}
        reply.update(json={'data': {'webhookDelete': {'success': True}}})
        await linear.delete_webhook('k', 'w1')

        reply.clear(); reply.update(status=401, json={'errors': [{'message': 'Authentication required', 'extensions': {'code': 'AUTHENTICATION_ERROR'}}]})
        await fails(linear.teams('bad'), lasting=True)
        reply.clear(); reply.update(status=200, json={'errors': [{'message': 'Forbidden', 'extensions': {'code': 'FORBIDDEN'}}]})
        await fails(linear.create_webhook('k', 't', 'u', 's'), lasting=True)
        reply.clear(); reply.update(status=400, json={'errors': [{'message': 'Argument Validation Error', 'extensions': {'code': 'INVALID_INPUT'}}]})
        await fails(linear.create_issue('k', 't', 'T', 'b', 1), lasting=False, rejected=True)
        reply.clear(); reply.update(status=503, text='busy')
        await fails(linear.comment('k', 'i', 'x'), lasting=False, rejected=False)
        reply.clear(); reply.update(status=429, json={'errors': [{'message': 'Rate limited', 'extensions': {'code': 'RATELIMITED'}}]})
        await fails(linear.comment('k', 'i', 'x'), lasting=False, rejected=False)
        reply.clear(); reply.update(raise_=True); reply['raise'] = True
        msg = await fails(linear.comment('lin_api_SECRETKEY', 'i', 'x'), lasting=False)
        assert 'SECRETKEY' not in msg

        reply.clear(); n = len(seen)
        await slack.post('https://hooks.slack.com/services/T/B/x', {'text': 'hi'})
        assert str(seen[-1].url) == 'https://hooks.slack.com/services/T/B/x' and json.loads(seen[-1].content) == {'text': 'hi'}
        reply.update(status=404, text='no_service')
        msg = await fails(slack.post('https://hooks.slack.com/services/T/B/SECRETPART', {'text': 'x'}), lasting=True)
        assert 'SECRETPART' not in msg
        reply.clear(); reply.update(status=403, text='invalid_token')
        await fails(slack.post('https://hooks.slack.com/services/T/B/x', {'text': 'x'}), lasting=True)
        reply.clear(); reply.update(status=400, text='invalid_payload')
        await fails(slack.post('https://hooks.slack.com/services/T/B/x', {'text': 'x'}), lasting=False, rejected=True)
        reply.clear(); reply.update(status=500, text='x')
        await fails(slack.post('https://hooks.slack.com/services/T/B/x', {'text': 'x'}), lasting=False, rejected=False)
        reply.clear(); n = len(seen)
        await fails(slack.post('https://evil.com/services/x', {'text': 'x'}), lasting=True)
        assert len(seen) == n, 'never sends to a URL outside hooks.slack.com'
    print('Passed: Linear and Slack clients use only their own hosts; lasting, passing and rejected failures; no secrets in errors.')

asyncio.run(main())
