"""Render a Strix Markdown report as a PDF, with a cover block describing how the assessment ran.

Raw HTML and images in the report are disabled: the report is written by the scan agent, so it must not
be able to make the renderer read local files or fetch URLs.
"""
from __future__ import annotations

import html
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from fpdf import FPDF
from fpdf.fonts import FontFace, TextStyle
from markdown_it import MarkdownIt

from .run_time import duration_line, run_time
from .agent_report import source_line

FONT_CANDIDATES = ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",)
_ASCII = {"→": "->", "←": "<-", "—": "-", "–": "-", "‘": "'", "’": "'", "“": '"',
          "”": '"', "…": "...", "•": "*", " ": " ", "✓": "v", "✗": "x"}


def _font() -> Path | None:
    for candidate in (os.environ.get("REPORT_FONT"), *FONT_CANDIDATES):
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    return None


def _clean(text: str, unicode_font: bool) -> str:
    text = "".join(ch for ch in text if ord(ch) < 0x10000 and (ch in "\n\t" or ord(ch) >= 32))  # no emoji/control
    if unicode_font:
        return text
    for k, v in _ASCII.items():
        text = text.replace(k, v)
    return text.encode("latin-1", "replace").decode("latin-1")


SEVERITY_TINT = {"Critical": "#f8dde1", "High": "#fbe4d5", "Medium": "#fbf1c7", "Low": "#dcefed", "Info": "#e6e9ec"}
_LIST_ITEM = re.compile(r"^ {0,3}(\d{1,9}[.)]|[-*+]) ")


def _split_lists(markdown: str) -> str:
    """CommonMark lets only a list that starts at 1 interrupt a paragraph, so "**Short-term**" followed by "3. Add ..."
    renders as one run-on paragraph. Put a blank line before any list that follows a line of text (outside code)."""
    out, fence, prev = [], None, ""
    for line in markdown.splitlines():
        m = re.match(r"^\s*(`{3,}|~{3,})", line)
        if m:
            fence = None if fence and m.group(1).startswith(fence) else (fence or m.group(1))
        elif (not fence and _LIST_ITEM.match(line) and prev.strip() and not _LIST_ITEM.match(prev)
              and not prev.startswith((" ", "\t", "#", "|", ">"))):
            out.append("")
        out.append(line)
        prev = line if not fence else ""
    return "\n".join(out)


def _markdown_html(report: str) -> str:
    md = MarkdownIt("commonmark", {"html": False}).enable("table").disable("image")
    body = md.render(_split_lists(report))
    body = re.sub(r"<(/?)h1>", r"<\1h2>", body)  # the cover owns the only h1
    # A two-column table with an empty header is a label/value list: give the labels a narrow column.
    body = re.sub(r"<table>\s*<thead>\s*<tr>\s*<th></th>\s*<th></th>\s*</tr>\s*</thead>",
                  '<table width="100%"><thead><tr><th width="24%"></th><th width="76%"></th></tr></thead>', body)
    # The findings-at-a-glance table: the title gets most of the width, the header a shade, severities a tint.
    glance = re.search(r"<table>\s*<thead>\s*<tr>\s*<th>ID</th>\s*<th>Severity</th>\s*<th>Title</th>\s*<th>Where</th>"
                       r"\s*<th>Status</th>\s*</tr>\s*</thead>.*?</table>", body, re.S)
    if glance:
        table = glance.group(0).split("</thead>", 1)[1]
        table = re.sub(r"<td>(" + "|".join(SEVERITY_TINT) + r")</td>",
                       lambda m: f'<td bgcolor="{SEVERITY_TINT[m.group(1)]}">{m.group(1)}</td>', table)
        head = ('<table width="100%"><thead><tr bgcolor="#eef1f4">' + "".join(
            f'<th width="{w}%">{t}</th>' for t, w in (("ID", 8), ("Severity", 12), ("Title", 46), ("Where", 20), ("Status", 14)))
            + "</tr></thead>")
        body = body.replace(glance.group(0), head + table)
    # fpdf2 justifies table text by default, which spreads the words of a narrow column far apart.
    return re.sub(r"<(td|th)((?: [a-z]+=\"[^\"]*\")*)>", r'<\1\2 align="left">', body)


_INK, _MUTED, _ACCENT = (24, 28, 33), (96, 104, 114), (46, 94, 30)
_STYLES = {
    "h1": TextStyle(color=_INK, font_size_pt=26, t_margin=0, b_margin=0.2),
    "h2": TextStyle(color=_ACCENT, font_size_pt=16, t_margin=9, b_margin=0.25),
    "h3": TextStyle(color=_INK, font_size_pt=12.5, t_margin=7, b_margin=0.2),
    "h4": TextStyle(color=_MUTED, font_size_pt=10.5, t_margin=4, b_margin=0.15),
    "blockquote": TextStyle(color=(138, 74, 0), t_margin=2, b_margin=2),
    # Inline code reads as code, like Slack's: its own colour (fpdf2 draws no shade behind inline text). The family
    # is set per render.
    "code": FontFace(color=(176, 34, 74)),
}
_CODE_BG, _CODE_RULE, _CODE_INK = (246, 248, 250), (221, 225, 230), (36, 41, 47)
_CODE_BLOCK = re.compile(r'<pre><code(?: class="[^"]*")?>(.*?)</code></pre>\n?', re.S)


def _code_lines(text: str, width: float, char_w: float) -> list[str]:
    """Hard-wrap code to the box: a line that runs past the edge continues on the next line, nothing is cut."""
    per_line = max(20, int(width / char_w))
    out = []
    for line in text.expandtabs(4).rstrip("\n").split("\n"):
        out.extend([line[i:i + per_line] for i in range(0, len(line), per_line)] or [""])
    return out


def _code_block(pdf: FPDF, text: str, mono: str) -> None:
    """A code block as a shaded, bordered box (like a Slack code block). A block taller than the room left on the
    page continues on the next page in a box of its own."""
    pad, size, gap = 3.0, 8.5, 3.0
    pdf.set_font(mono, size=size)
    line_h = size * 0.3528 * 1.35
    lines = _code_lines(text, pdf.epw - 2 * pad, pdf.get_string_width("M"))
    pdf.ln(gap)
    while lines:
        bottom = pdf.h - pdf.b_margin
        room = int((bottom - pdf.y - 2 * pad) // line_h)
        if room < min(3, len(lines)):
            pdf.add_page()
            continue
        chunk, lines = lines[:room], lines[room:]
        top = pdf.y
        pdf.set_fill_color(*_CODE_BG)
        pdf.set_draw_color(*_CODE_RULE)
        pdf.rect(pdf.l_margin, top, pdf.epw, len(chunk) * line_h + 2 * pad, style="DF", round_corners=True, corner_radius=1.5)
        pdf.set_text_color(*_CODE_INK)
        pdf.set_xy(pdf.l_margin + pad, top + pad)
        for line in chunk:
            pdf.set_x(pdf.l_margin + pad)
            pdf.cell(pdf.epw - 2 * pad, line_h, line, new_x="LMARGIN", new_y="NEXT")
        pdf.set_y(top + len(chunk) * line_h + 2 * pad)
        if lines:
            pdf.add_page()
    pdf.ln(gap + 1)
    pdf.set_draw_color(214, 219, 224)  # table rules again


def _no_images(src: str) -> str:
    raise ValueError("images are not rendered in reports")


def _goal_title(goal) -> str:
    try:
        from .copilot import GOALS
    except Exception:  # noqa: BLE001 - the cover still works without the goal descriptions
        GOALS = {}
    return GOALS.get(goal) or str(goal or "-")


def _cover_html(job: dict, summary: dict | None = None) -> str:
    ran = job.get("run_time") or run_time(job)
    started, ended = (datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if t else "-" for t in (ran["started"], ran["ended"]))
    usage = job.get("usage") or {}
    targets = ", ".join(job.get("targets") or [job.get("target", "")])
    summary = summary or {}
    cover = ('<p><font size="8" color="#606872">STRIX CONSOLE  ·  SECURITY ASSESSMENT</font></p>'
             "<h1>Security assessment report</h1>"
             f'<p><font size="13" color="#2e5e1e">{html.escape(summary.get("place") or targets)}</font></p>')
    counts = summary.get("counts")
    if counts:
        cover += '<table width="100%" border="0" cellpadding="3"><thead><tr>' + "".join(
            f'<th width="20%" align="center" bgcolor="{SEVERITY_TINT[s.capitalize()]}">{n} {s.capitalize()}</th>'
            for s, n in counts.items()) + "</tr></thead></table>"
    rows = [("Targets", targets), ("Started by", source_line(job)), ("Started", started), ("Ended", ended), ("Duration", duration_line(job)),
            ("Status", str(job.get("status", "-")).replace("_", " ").capitalize()),
            ("Goal", _goal_title(job.get("goal"))), ("Scan depth", str(job.get("mode", "-")).capitalize()),
            ("Model", job.get("configured_model") or "-"),
            ("Cost", f"${usage['cost_usd']:.2f} of ${job.get('budget_usd', 0):.2f} budget" if usage.get("cost_usd") is not None else f"budget ${job.get('budget_usd', 0):.2f}"),
            ("Steps", str(job.get("total_steps") or "-")), ("Assessment", str(job.get("id") or "-"))]
    cover += '<h3>How it ran</h3><table width="100%"><thead><tr><th width="24%"></th><th width="76%"></th></tr></thead><tbody>' + "".join(
        f'<tr><td align="left">{html.escape(k)}</td><td align="left">{html.escape(str(v))}</td></tr>' for k, v in rows) + "</tbody></table>"
    skills = job.get("skills") or []
    cover += "<h3>Strix skills</h3>" + ("<ul>" + "".join(f"<li>{html.escape(str(s))}</li>" for s in skills) + "</ul>" if skills else "<p>none</p>")
    if job.get("instructions"):
        cover += "<h3>Instructions given to the agent</h3><p>" + html.escape(job["instructions"]).replace("\n", "<br>") + "</p>"
    return cover


class _ReportPDF(FPDF):
    """A running header (what this is) and footer (who may read it, page X of Y) on every page after the cover."""
    running_title = ""
    body_family = "Helvetica"

    def header(self):
        if self.page_no() == 1:
            return
        self.set_y(8)
        self.set_font(self.body_family, size=7.5)
        self.set_text_color(*_MUTED)
        self.cell(self.epw, 5, self.running_title, align="L")
        self.set_draw_color(220, 224, 228)
        self.line(self.l_margin, 13.5, self.w - self.r_margin, 13.5)
        self.set_y(self.t_margin)  # body text starts below the header, not on top of it

    def footer(self):
        self.set_y(-12)
        self.set_font(self.body_family, size=7.5)
        self.set_text_color(*_MUTED)
        self.cell(self.epw * 0.75, 5, "Confidential: contains working exploit details. Share only with the people who fix it.", align="L")
        self.cell(self.epw * 0.25, 5, f"Page {self.page_no()} of {{nb}}", align="R")


def render_pdf(report: str, job: dict, summary: dict | None = None) -> bytes:
    font = _font()
    pdf = _ReportPDF(format="A4")
    pdf.set_margins(18, 19, 18)
    pdf.set_auto_page_break(True, margin=18)
    family = "Helvetica"
    if font:
        pdf.add_font("Report", "", str(font))
        bold = font.with_name(font.stem + "-Bold" + font.suffix)
        pdf.add_font("Report", "B", str(bold if bold.is_file() else font))
        pdf.add_font("Report", "I", str(font))
        pdf.add_font("Report", "BI", str(bold if bold.is_file() else font))
        family = "Report"
    mono = "Courier"
    mono_file = font.with_name("DejaVuSansMono.ttf") if font else None
    if font and mono_file.is_file():
        # Every style: bold or italic inline code (**`x`**) asks for ReportMono B/I/BI.
        mono_bold = mono_file.with_name(mono_file.stem + "-Bold" + mono_file.suffix)
        mono_bold = mono_bold if mono_bold.is_file() else mono_file
        for style, path in (("", mono_file), ("B", mono_bold), ("I", mono_file), ("BI", mono_bold)):
            pdf.add_font("ReportMono", style, str(path))
        mono = "ReportMono"
    elif font:
        mono = family
    pdf.body_family = family
    pdf.set_draw_color(214, 219, 224)  # table rules: light gray, not black
    pdf.set_line_width(0.2)
    pdf.set_font(family, size=10)
    styles = {**_STYLES, "code": _STYLES["code"].replace(family=mono), "pre": TextStyle(font_family=mono)}

    def html_out(text: str) -> None:
        # Code blocks are drawn as boxes of their own; the text around them goes through fpdf2's HTML renderer.
        at = 0
        for m in _CODE_BLOCK.finditer(text):
            if text[at:m.start()].strip():
                write(text[at:m.start()])
            _code_block(pdf, _clean(html.unescape(m.group(1)), bool(font)), mono)
            pdf.set_font(family, size=10)
            pdf.set_text_color(0)
            at = m.end()
        if text[at:].strip():
            write(text[at:])

    def write(text: str) -> None:
        pdf.write_html(_clean(text, bool(font)), font_family=family, image_map=_no_images, li_prefix_color=(110, 120, 128),
                       tag_styles=styles, table_line_separators=True, ul_bullet_char="disc" if font else "-")
    pdf.set_title(_clean(f"Strix assessment - {job.get('target', '')}", bool(font)))
    pdf.set_creator("Strix Console")
    pdf.add_page()
    pdf.running_title = _clean("Security assessment · " + ((summary or {}).get("place") or job.get("target", "")), bool(font))
    cover = _cover_html(job, summary)
    html_out(cover)
    pdf.add_page()
    html_out(_markdown_html(report))
    return bytes(pdf.output())
