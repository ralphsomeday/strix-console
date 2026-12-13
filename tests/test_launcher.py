"""Exercise the wrapper when the package exports a same-named function."""
import os,runpy,sys,types
from pathlib import Path
from unittest.mock import patch
root=Path(__file__).resolve().parents[1]
parent=types.ModuleType('strix.interface');parent.__path__=[]
parent.main=lambda:None
module=types.ModuleType('strix.interface.main')
called=[]
def entry():
    module.check_docker_installed();module.pull_docker_image();called.append(True)
module.main=entry
strix=types.ModuleType('strix');strix.__path__=[];strix.interface=parent
backend=types.ModuleType('railway_backend');backend.register=lambda:None
with patch.dict(sys.modules,{'strix':strix,'strix.interface':parent,'strix.interface.main':module,'railway_backend':backend}),patch.dict(os.environ,{'STRIX_RUNTIME_BACKEND':'railway_local','RAILWAY_PROJECT_ID':'test-project'}):
    runpy.run_path(str(root/'runtime/cli.py'),run_name='__main__')
assert called==[True]
print('Passed: launcher resolves actual module despite same-named function export.')
