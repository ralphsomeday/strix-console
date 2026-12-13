import os,sys
sys.path.insert(0,'/opt/railgenius')
from railway_backend import register
register()
from importlib import import_module

# strix.interface exports a function named main; import the actual module.
app = import_module("strix.interface.main")
if os.environ.get("STRIX_CONSOLE_BUDGET_CONTROL") == "1":
    from budget_control import install
    install(import_module("strix.interface.cli"))

def check_runtime():
    if os.environ.get('STRIX_RUNTIME_BACKEND')!='railway_local':
        raise RuntimeError('Unexpected runtime; Docker checks must not be bypassed for another backend')
    if not os.environ.get('RAILWAY_PROJECT_ID'):
        raise RuntimeError('Railway context missing')
app.check_docker_installed=check_runtime
app.pull_docker_image=check_runtime
app.main()
