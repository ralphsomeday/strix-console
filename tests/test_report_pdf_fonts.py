"""Regression (0.14.0): a report with bold or italic inline code (**`x`**) crashed the PDF download with
"Undefined font: reportmonoB" because only the regular monospace font was registered. Production has DejaVuSans
and DejaVuSansMono but may lack their bold files; every style of both families must be registered."""
import os,sys,pathlib,shutil,tempfile
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from unittest.mock import patch
import app.report_pdf as rp
source=next((p for p in ('/System/Library/Fonts/Supplemental/Arial Unicode.ttf','/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf') if pathlib.Path(p).is_file()),None)
assert source,'a TrueType font is needed for this test'
report='# Findings\n\n**`POST /api/orders`** returns other users\' orders, see *`order_id`* and ***`both`***.\n\n```\ncode block\n```\n'
job={'id':'abc','target':'https://a.example','created':1797117544,'status':'completed','mode':'standard','budget_usd':5}
with tempfile.TemporaryDirectory() as d:
    sans=pathlib.Path(d)/'DejaVuSans.ttf';shutil.copy(source,sans);shutil.copy(source,pathlib.Path(d)/'DejaVuSansMono.ttf')
    with patch.dict(os.environ,{'REPORT_FONT':str(sans)}):
        pdf=rp.render_pdf(report,job)
assert pdf.startswith(b'%PDF') and len(pdf)>2000
print('Passed: bold and italic inline code render in the PDF report.')
