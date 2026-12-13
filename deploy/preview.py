"""Local visual preview: serves assets; all API requests return unauthenticated."""
from http.server import ThreadingHTTPServer,SimpleHTTPRequestHandler
from pathlib import Path
R=Path(__file__).resolve().parents[1]/'app'
class Handler(SimpleHTTPRequestHandler):
 def __init__(self,*args,**kwargs):super().__init__(*args,directory=str(R),**kwargs)
 def do_GET(self):
  if self.path.startswith('/api/'):
   self.send_response(401);self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(b'{"detail":"Sign in required"}');return
  if self.path=='/':self.path='/static/index.html'
  return super().do_GET()
 def log_message(self,*args):pass
ThreadingHTTPServer(('127.0.0.1',8791),Handler).serve_forever()
