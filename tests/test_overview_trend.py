"""0.26.0: open findings over time, rebuilt from what is kept: a finding is open from first_seen until it was closed."""
import sys,pathlib
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from app.overview_history import open_at,open_series
day=86400;now=1_000_000_000.0
def f(sev,status,first,status_at=None,last=None):return {'severity':sev,'status':status,'first_seen':first,'status_at':status_at,'last_seen':last}
rows=[f('high','open',now-10*day),
      f('high','fixed',now-20*day,status_at=now-5*day),
      f('low','accepted',now-3*day),                      # old row without status_at: closed when first seen
      f('medium','false_positive',now-8*day,last=now-6*day),  # no status_at: closed at last_seen
      f('critical','open',None),                          # no first_seen: left out
      f('bogus','open',now-2*day)]                        # unknown severity counts as info
z={'critical':0,'high':0,'medium':0,'low':0,'info':0}
assert open_at(rows,now)==z|{'high':1,'info':1},open_at(rows,now)
assert open_at(rows,now-7*day)==z|{'high':2,'medium':1},'the fixed one was still open a week ago, the false positive too'
assert open_at(rows,now-15*day)==z|{'high':1}
s=open_series(rows,now,days=365)
assert s[-1]['at']==now and s[-1]['high']==1 and all(s[i]['at']<s[i+1]['at'] for i in range(len(s)-1)),'oldest first, ends now'
assert len(s)==21 and s[0]['at']==now-20*day,'starts on the day of the first finding, not a year of zeros'
assert all(min(p[k] for k in z)>=0 for p in s),'never negative'
assert len(open_series(rows,now,days=7))==8,'at most days+1 points'
assert open_series([],now)==[],'no findings: no trend'
assert open_series([f('high','open',None)],now)==[]
print('Passed: open findings over time are rebuilt from first seen and closed times.')
import random,time as _t
random.seed(7);many=[f(random.choice(list(z)),random.choice(['open','fixed','accepted']),now-random.uniform(0,400)*day,status_at=now-random.uniform(0,400)*day) for _ in range(3000)]
s=open_series(many,now);assert all(p|{}=={'at':p['at']}|open_at(many,p['at']) for p in s[::37]+[s[0],s[-1]]),'the fast series agrees with counting each point'
t0=_t.perf_counter();open_series(many*3,now);assert _t.perf_counter()-t0<3.0,'9000 findings over a year in well under the 15 s poll'
print('Passed: the series is fast and matches point counts.')
assert open_series([f('high','open',now-3*day),f('low','open',now+5*day),f('low','fixed',now-2*day,status_at=now+day)],now)[-1]=={'at':now,'critical':0,'high':1,'medium':0,'low':1,'info':0},'times after now (clock skew) do not crash'
print('Passed: clock skew is safe.')
