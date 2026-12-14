"""0.18.1: the PDF report reads cleanly. Text on every page after the cover starts below the running header (it used
to print on top of it), and code blocks sit in a shaded, bordered box like a Slack code block, wrapping long lines
and continuing onto the next page in a box of their own."""
import sys, pathlib
R = pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0, str(R))
from unittest.mock import patch
import app.report_pdf as rp

lines, boxes = [], []
real_line, real_rect = rp.FPDF._render_styled_text_line, rp.FPDF.rect


def spy_line(self, text_line, *a, **k):
    text = "".join(f.string for f in text_line.fragments)
    if text.strip():
        lines.append((self.page_no(), self.y, self.x, text, text_line.fragments[0].font_family, getattr(self, "_mark", "body")))
    return real_line(self, text_line, *a, **k)


def spy_rect(self, x, y, w, h, style=None, *a, **k):
    boxes.append((self.page_no(), x, y, w, h, style, self.fill_color))
    return real_rect(self, x, y, w, h, style, *a, **k)


def mark(name, fn):
    def run(self):
        self._mark = name
        try:
            return fn(self)
        finally:
            self._mark = "body"
    return run


para = "Two API endpoints return complete firm and project records to unauthenticated callers who know the id. " * 3
code = "\n".join(['{', '  "id": "3f41c505-0104-54f0-9380-c1065a75afad",', '  "name": "Demo firm",'] +
                 [f'  "line_{i}": "value {i}",' for i in range(90)] + ['  "long": "' + "x" * 220 + '"', '}'])
report = "# Findings\n\n" + "\n\n".join([para] * 14) + "\n\n```json\n" + code + "\n```\n\nAfter the code, the report goes on.\n"
job = {"id": "abc", "target": "https://a.example", "created": 1797117544, "status": "completed", "mode": "standard",
       "budget_usd": 5, "instructions": "Assess everything.\n" * 30}

import os
with patch.dict(os.environ, {"REPORT_FONT": ""}), patch.object(rp, "FONT_CANDIDATES", ()), \
     patch.object(rp.FPDF, "_render_styled_text_line", spy_line), patch.object(rp.FPDF, "rect", spy_rect), \
     patch.object(rp._ReportPDF, "header", mark("header", rp._ReportPDF.header)), \
     patch.object(rp._ReportPDF, "footer", mark("footer", rp._ReportPDF.footer)):
    pdf_bytes = rp.render_pdf(report, job)
    pdf = rp._ReportPDF(format="A4")
assert pdf_bytes.startswith(b"%PDF")

body = [l for l in lines if l[5] == "body"]
pages = max(l[0] for l in lines)
assert pages >= 4, pages
assert any(l[5] == "header" for l in lines), "the running header is still printed"
late = [l for l in body if l[0] > 1 and l[1] < 16]
assert not late, f"body text printed over the running header: {late[:3]}"
assert all(l[1] < pdf.h - 18 for l in body), "no body text in the footer area"

# Code blocks: monospace lines inside a shaded box, wrapped to the box, one box per page they cover.
code_lines = [l for l in body if "line_" in l[3] or '"id"' in l[3] or "xxxx" in l[3]]
assert code_lines and all("mono" in l[4].lower() or "courier" in l[4].lower() for l in code_lines), code_lines[:2]
shade = [b for b in boxes if b[5] and "F" in b[5].upper()]
code_pages = sorted({l[0] for l in code_lines})
assert len(code_pages) >= 2, "the long code block continues onto the next page"
for page in code_pages:
    on_page = [l for l in code_lines if l[0] == page]
    box = [b for b in shade if b[0] == page and b[2] <= min(l[1] for l in on_page) and b[2] + b[4] >= max(l[1] for l in on_page)]
    assert box, f"code on page {page} sits in a shaded box"
    x, w = box[0][1], box[0][3]
    assert all(l[2] > x for l in on_page), "code is padded inside the box"
assert sum("xxxx" in l[3] for l in code_lines) >= 2, "a long line wraps instead of running off the page"
assert all(len(l[3]) <= 100 for l in code_lines), "no code line is wider than the box"
assert any("After the code" in l[3] for l in body), "the report continues after a code block"
after = next(l for l in body if "After the code" in l[3])
last_code = max(code_lines, key=lambda l: (l[0], l[1]))
assert (after[0], after[1]) > (last_code[0], last_code[1] + 4), "space between the code box and the next paragraph"

# Inline code reads as code: its own colour, like Slack's inline code.
assert rp._STYLES["code"].color is not None
print("Passed: body text starts below the running header; code blocks are shaded boxes that wrap and continue across pages.")
