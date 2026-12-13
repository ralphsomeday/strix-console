"""Redaction must catch the forms browsers and JavaScript produce, written out by hand (not via Python's own quote)."""
import sys,pathlib,json
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from app.redact import redact, redact_json
PW='P@ss w0rd!~*é"/\\'
forms={
 'raw':PW,
 'encodeURIComponent':'P%40ss%20w0rd!~*%C3%A9%22%2F%5C',
 'browser form post':'P%40ss+w0rd%21%7E*%C3%A9%22%2F%5C',
 'lowercase hex':'P%40ss%20w0rd!~*%c3%a9%22%2f%5c',
 'JSON ensure_ascii=False':'P@ss w0rd!~*é\\"/\\\\',
 'JSON \\u and \\/':'P@ss w0rd!~*\\u00e9\\"\\/\\\\',
 'JSON inside JSON':'P@ss w0rd!~*é\\\\\\"/\\\\\\\\',
 'HTML':'P@ss w0rd!~*é&quot;/\\',
}
vals={PW:'[persona buyer-a secret]'}
for name,form in forms.items():
 out=redact(('before '+form+' after').encode(),vals)
 assert out==b'before [persona buyer-a secret] after',(name,out)
# simple common shapes
for pw,enc in [('P@ssw0rd!','P%40ssw0rd!'),('p@ss*word','p%40ss*word'),('a~b cdef','a%7Eb+cdef')]:
 assert redact(f'x={enc}&y'.encode(),{pw:'[s]'})==b'x=[s]&y',(pw,enc)
# JSON redaction works on values and never breaks the document, even for passwords that are JSON words
for pw in ('null','true','steps'):
 doc={'steps':[{'cmd':f'login {pw}','ok':True,'v':None}]}
 got=redact_json(doc,{pw:'[s]'})
 assert got=={'steps':[{'cmd':'login [s]','ok':True,'v':None}]},got
assert redact(b'nothing here',vals)==b'nothing here'
print('Passed: redaction catches browser, JavaScript, JSON and HTML encodings of persona secrets.')
