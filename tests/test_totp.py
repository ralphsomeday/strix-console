"""RFC 6238 TOTP codes, stdlib only."""
import sys,pathlib,base64
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from app.totp import totp
s=base64.b32encode(b"12345678901234567890").decode()
assert totp(s,at=59,digits=8)=="94287082"
assert totp(s,at=59)=="287082"
assert totp(s,at=1111111109,digits=8)=="07081804"
assert totp(s.lower()[:8]+" "+s.lower()[8:],at=59)=="287082",'lowercase and spaced secrets'
assert len(totp(s))==6
print('Passed: TOTP matches the RFC 6238 vectors.')
