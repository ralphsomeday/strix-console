import json,pathlib,subprocess,os,signal
R=pathlib.Path(__file__).resolve().parents[1];P=R/'.private';rows=[]
for name,port,module in [('worker',8788,'app.worker:create_app'),('web',8787,'app.web:create_app')]:
 env={'PATH':os.environ['PATH'],'HOME':str(P),'PYTHONPATH':str(R),**json.loads((P/(name+'-env.json')).read_text())}
 log=(P/(name+'.log')).open('a');pr=subprocess.Popen([str(R/'.venv/bin/python'),'-m','uvicorn',module,'--factory','--host','127.0.0.1','--port',str(port),'--no-access-log'],cwd=R,env=env,stdout=log,stderr=log,start_new_session=True);rows.append({'name':name,'pid':pr.pid,'port':port})
(P/'processes.json').write_text(json.dumps(rows));print('Started isolated loopback dashboard and worker; process IDs saved privately.')
