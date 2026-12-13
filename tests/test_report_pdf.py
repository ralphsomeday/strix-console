"""0.9.3: PDF report with a run-configuration cover; report text can't make the renderer read files or fetch URLs."""
import os,sys,pathlib,re
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from unittest.mock import patch
import app.report_pdf as rp
report='''# Security Penetration Test Report
**Generated:** today → done — “quoted” 🚀
## Findings
| Severity | Title |
|---|---|
| High | IDOR on /api/x |
```
curl -s https://a.example/api   # box ─┐
```
![leak](file:///etc/passwd) <img src="/etc/passwd"> <img src="http://169.254.169.254/x">
- one
- two
'''
job={'id':'abc','target':'https://a.example','targets':['https://a.example','https://b.example'],'created':1797117544,'status':'completed',
     'mode':'standard','configured_model':'openai/x','budget_usd':5,'usage':{'cost_usd':4.59},'total_steps':336,'goal':'full',
     'skills':['vulnerabilities/idor'],'instructions':'Assess everything.\nNo destructive actions.'}
html_body=rp._markdown_html(report)
assert '<img' not in html_body and '&lt;img' in html_body,'raw HTML is escaped and images are not rendered'
assert '<table>' in html_body and '<h2>Security Penetration' in html_body
fetched=[]
with patch('fpdf.html.HTML2FPDF.handle_starttag',wraps=None) if False else patch.object(rp.FPDF,'image',side_effect=lambda *a,**k:fetched.append(a)):
    for font in (None, '/System/Library/Fonts/Supplemental/Arial Unicode.ttf'):
        with patch.dict(os.environ,{'REPORT_FONT':font} if font else {},clear=False), patch.object(rp,'FONT_CANDIDATES',()):
            if font and not pathlib.Path(font).is_file(): continue
            pdf=rp.render_pdf(report,job)
            assert pdf.startswith(b'%PDF') and len(pdf)>2000,(font,len(pdf))
assert not fetched,'the renderer never loads an image'
# Console endpoint streams a PDF; static wiring in the UI
web=(R/'app/web.py').read_text();src=(R/'frontend/src/main.jsx').read_text();css=(R/'frontend/src/style.css').read_text()
assert '"/api/jobs/{job_id}/report.pdf"' in web and 'media_type="application/pdf"' in web and 'asyncio.to_thread(render_pdf' in web
assert "Download PDF report" in src and 'function MoreMenu(' in src and 'function SevTiles(' in src
assert 'Stop assessment' in src.split('<div className="heading-side">')[1].split('</div></div>')[0],'every page action sits in the heading'
assert '.agent-timeline li{grid-template-columns:72px 14px minmax(0,1fr)}' in css
assert 'fonts-dejavu-core' in (R/'deploy/railway/api.Dockerfile').read_text()
assert '<SevTiles sev={j.severities}/>' in src and '<dt>Findings</dt>' in src and '<UsageLine job={job} sev={sevOf(job,map)}/>' in src
assert 'function AgentSheet({data,x,onOpenFinding})' in (R/'frontend/src/activity.jsx').read_text(),'the Activity graph opens one agent at a time (replaces the step map rows)'
assert '<div className="connections-layout"><ConnectionList' in src and 'className="model-help"' in src and '.connections-layout{display:grid;grid-template-columns:270px minmax(0,1fr)' in css
assert 'settings-two conn-fields' in src and '.settings-two.conn-fields{margin-top:22px}' in css and "v===0||v>=1" in src and '.workers-panel{margin-top:20px}' in css and 'className="budget-meter"' in src and '.budget-form-actions{margin-left:auto' in css and 'Spent {money(p.usage.cost_usd)}' not in src
assert 'Cyber safeguards flagged|ModelRefusalError' in src and 'Cyber Verification Program' in src
assert "provider==='anthropic'&&<p className=\"provider-note\">" in src and '.job-row>.badge{min-width:86px;justify-content:center}' in css
# 0.17.3: a report that reads well on paper
from app.agent_report import compose, overview
md=compose(job,[{'id':'f1','title':'Webhook accepts forged notifications','severity':'medium','method':'POST','target':'https://a.example/x'},
               {'id':'f2','title':'Brands readable','severity':'info','method':'GET','endpoint':'/rest/v1/brands','target':'https://a.example'}],None,
           "**Immediate**\n\n1. Fix the webhook.\n\n**Short-term**\n3. Add validation.\n4. Fix the policies.\n",include_meta=False)
assert '| POST · a.example |' in md and '| GET /rest/v1/brands |' in md,'Where names the host when the endpoint was not recorded'
h=rp._markdown_html(md)
assert '<td>' not in h and '<th>' not in h,'every cell is left aligned: fpdf2 justifies table text by default, which spreads words apart'
assert '<th width="8%" align="left">ID</th>' in h and '<th width="46%" align="left">Title</th>' in h,'the glance table gives the title most of the width'
assert 'bgcolor="#fbf1c7" align="left">Medium</td>' in h,'severity cells are tinted'
assert '<ol start="3">' in h,'a numbered list that starts at 3 right after a line of text is still a list'
assert all(rp._STYLES[t].b_margin<=0.3 for t in ('h2','h3','h4')),'no large gap under headings (fpdf2 multiplies b_margin by the font size)'
o=overview([{'severity':'medium','application':'shop','environment':'Production'}],None)
assert o=={'counts':{'critical':0,'high':0,'medium':1,'low':0,'info':0},'place':'shop · Production'}
cover=rp._cover_html(job,o)
assert 'Broad check' in cover and 'Completed' in cover and 'shop · Production' in cover and '1 Medium' in cover,'the cover names the goal and shows the severity counts'
assert 'def footer(self)' in (R/'app/report_pdf.py').read_text() and 'Page {self.page_no()} of {{nb}}' in (R/'app/report_pdf.py').read_text()
assert 'render_pdf, compose(job, tracked, details, narrative, include_meta=False, wrap=90), job, report_overview(tracked, details)' in web
print('Passed: PDF with cover, no image/HTML from report text, actions grouped in the heading, step map columns fixed.')
