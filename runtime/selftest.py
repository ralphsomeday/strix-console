import asyncio, json, os, sys, importlib.metadata, subprocess, pathlib, threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
sys.path.insert(0,'/opt/railgenius')
from railway_backend import register
from strix.runtime import session_manager as sm
class Lab(BaseHTTPRequestHandler):
 def do_GET(self):
  self.send_response(200);self.end_headers();self.wfile.write(b'railgenius-owned-strix-lab')
 def log_message(self,*a):pass
async def main():
 import faulthandler
 faulthandler.dump_traceback_later(20,repeat=False)
 assert importlib.metadata.version('strix-agent')=='1.8.1'
 assert os.getuid()!=0,'Scanner must run as nonroot'
 register();server=ThreadingHTTPServer(('127.0.0.1',18765),Lab);threading.Thread(target=server.serve_forever,daemon=True).start()
 try:
  bundle=await sm.create_or_reuse(scan_id='rg-runtime-probe',image='not-used-on-railway',local_sources=[],proxy=False)
  print('BUNDLE',list(bundle),flush=True)
  session=bundle['session']
  result=await session.exec('sh','-c','curl --noproxy "*" -fsS http://127.0.0.1:18765/',timeout=30)
  assert result.exit_code==0 and b'railgenius-owned-strix-lab' in result.stdout,repr(result)
  result=await session.exec('sh','-c','printf strix-runtime-persistence > /workspace/probe.txt; cat /workspace/probe.txt',timeout=30)
  assert result.exit_code==0 and b'strix-runtime-persistence' in result.stdout
  result=await session.exec('sh','-c','nmap --unprivileged -sT -Pn -p 18765 127.0.0.1',timeout=30)
  assert result.exit_code==0 and b'open' in result.stdout,(result.exit_code,result.stdout.decode(errors='replace'),result.stderr.decode(errors='replace'))
  print('RG_CHECK tcp-tool-passed',flush=True)
  browser=await session.exec('sh','-c','timeout 30s agent-browser --session rg-runtime-probe open http://127.0.0.1:18765/ > /workspace/browser-open.out 2>&1; rc=$?; cat /workspace/browser-open.out; exit $rc',timeout=40)
  assert browser.exit_code==0,(browser.stdout.decode(errors='replace'),browser.stderr.decode(errors='replace'))
  print('RG_CHECK browser-passed',flush=True)
  await session.exec('sh','-c','timeout 15s agent-browser --session rg-runtime-probe close > /workspace/browser-close.out 2>&1; cat /workspace/browser-close.out',timeout=20)
  print('RG_CHECK browser-closed',flush=True)
  from strix.interface.viewer.server import serve,authorized_url
  import urllib.request,urllib.error,http.cookiejar
  probe=pathlib.Path('/workspace/strix_runs/runtime-fixture');probe.mkdir(parents=True,exist_ok=True)
  viewer,url,token=serve(probe,host='127.0.0.1',port=18766,open_browser=False)
  try:
   print('RG_CHECK viewer-started',flush=True)
   direct=urllib.request.build_opener(urllib.request.ProxyHandler({}))
   try:direct.open(url+'/api/run',timeout=5);raise AssertionError('Viewer exposed unauthenticated run data')
   except urllib.error.HTTPError as error:assert error.code in (401,403),error.code
   print('RG_CHECK viewer-denied',flush=True)
   client=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
   client.open(authorized_url(url,token),timeout=5).read()
   print('RG_CHECK viewer-token-exchanged',flush=True)
   assert client.open(url+'/api/run',timeout=5).status==200
   print('RG_CHECK viewer-read',flush=True)
  finally:viewer.shutdown();viewer.server_close()
  print('RG_CHECK viewer-closed',flush=True)
  print(json.dumps({'version':'1.8.1','runtime':'railway_local','dockerDaemonUsed':False,'nonroot':True,'ownedLabHttp':True,'workspaceWrite':True,'tcpTool':True,'browserOwnedLab':True,'viewerUnauthorizedRejected':True,'viewerAuthorizedRead':True,'viewerFixtureOnly':True}),flush=True)
 finally:
  await sm.cleanup('rg-runtime-probe');server.shutdown()
asyncio.run(main())
