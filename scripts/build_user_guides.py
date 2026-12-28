"""Developer-only guide build: Markdown -> same-domain HTML + downloadable PDF.

Requires reportlab in the build environment only; never imported by the app.
Run after editing either guide. The VPS serves the committed static files.
"""

import html
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def inline(text):
    text = html.escape(text)
    text = re.sub(r"\[([^\]]+)\]\((https://[^\s)]+)\)", r'<a href="\2"><u><font color="#12669d">\1</font></u></a>', text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    return re.sub(r"`(.+?)`", r"<code>\1</code>", text)


def blocks(text):
    for block in re.split(r"\n\s*\n", text.strip()):
        if block.startswith("#"):
            match = re.match(r"(#{1,3})\s+(.+)", block)
            if not match:
                raise ValueError("Unsupported guide heading")
            yield "h" + str(len(match[1])), match[2]
        elif block.startswith("- ") or re.match(r"\d+\. ", block):
            for line in block.splitlines():
                yield "li", line
        else:
            yield "p", " ".join(block.splitlines())


def build():
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import SimpleDocTemplate, Paragraph

    fonts = Path("C:/Windows/Fonts")
    regular = fonts / "arial.ttf"
    bold = fonts / "arialbd.ttf"
    if not regular.is_file():
        fonts = Path("/usr/share/fonts/truetype/dejavu")
        regular, bold = fonts / "DejaVuSans.ttf", fonts / "DejaVuSans-Bold.ttf"
    pdfmetrics.registerFont(TTFont("Guide", str(regular)))
    pdfmetrics.registerFont(TTFont("GuideBold", str(bold)))
    pdfmetrics.registerFontFamily("Guide", normal="Guide", bold="GuideBold", italic="Guide", boldItalic="GuideBold")
    styles = {
        "p": ParagraphStyle("body", fontName="Guide", fontSize=10, leading=13.5, spaceAfter=6, alignment=TA_LEFT, allowWidows=0, allowOrphans=0),
        "li": ParagraphStyle("list", fontName="Guide", fontSize=10, leading=13.5, leftIndent=8, spaceAfter=4, allowWidows=0, allowOrphans=0),
        "h1": ParagraphStyle("title", fontName="GuideBold", fontSize=19, leading=24, spaceAfter=14, keepWithNext=True),
        "h2": ParagraphStyle("section", fontName="GuideBold", fontSize=15, leading=19, spaceBefore=10, spaceAfter=9, keepWithNext=True),
        "h3": ParagraphStyle("subsection", fontName="GuideBold", fontSize=11.5, leading=16, spaceBefore=9, spaceAfter=7, keepWithNext=True),
    }
    output = ROOT / "static"
    output.mkdir(exist_ok=True)
    for locale in ("ru", "en"):
        source = ROOT / "docs" / ("USER_GUIDE_AI_PROJECT_CONTROL_AGENT_" + locale.upper() + ".md")
        content = list(blocks(source.read_text(encoding="utf-8")))
        elements = []
        for kind, text in content:
            tag = "p" if kind == "li" else kind
            elements.append(f'<{tag}>{inline(text)}</{tag}>')
        download = "Скачать PDF" if locale == "ru" else "Download PDF"
        title = "Руководство пользователя" if locale == "ru" else "User Guide"
        page = f'''<!doctype html><html lang="{locale}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title} — AI Project Control Agent</title>
<style>body{{font:16px/1.6 Arial,sans-serif;color:#172b45;background:#f4f7fb;margin:0}}main{{max-width:880px;margin:auto;padding:24px;background:white}}header{{display:flex;justify-content:space-between;gap:16px;flex-wrap:wrap;border-bottom:2px solid #176ca4;padding-bottom:14px}}a{{color:#12669d}}h1{{font-size:28px;line-height:1.3}}h2{{font-size:23px;margin-top:30px}}h3{{font-size:19px}}code{{background:#eef2f7;padding:2px 4px}}@media(max-width:600px){{main{{padding:16px}}h1{{font-size:24px}}}}</style></head>
<body><main><header><strong>AI Project Control Agent</strong><a href="user_guide_{locale}.pdf" download>{download}</a></header>{''.join(elements)}</main></body></html>'''
        (output / f"user_guide_{locale}.html").write_text(page, encoding="utf-8")
        story = []
        for kind, text in content:
            text = text.replace("—", "-").replace("–", "-").replace("‑", "-")
            markup = inline(text).replace("<code>", '<font name="Guide">').replace("</code>", "</font>")
            story.append(Paragraph(markup, styles[kind]))
        def footer(canvas, doc):
            canvas.setFont("Guide", 8)
            canvas.setFillColor(colors.HexColor("#52647a"))
            canvas.drawString(18 * mm, 10 * mm, "AI Project Control Agent | " + locale.upper())
            canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, str(doc.page))
        SimpleDocTemplate(str(output / f"user_guide_{locale}.pdf"), pagesize=A4, leftMargin=18 * mm,
                          rightMargin=18 * mm, topMargin=18 * mm, bottomMargin=18 * mm,
                          title="AI Project Control Agent - " + title, author="AI Project Control Agent").build(
                              story, onFirstPage=footer, onLaterPages=footer)


if __name__ == "__main__":
    build()
