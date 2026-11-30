import re
from io import BytesIO
from xml.sax.saxutils import escape, quoteattr

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import HRFlowable, KeepTogether, Paragraph, SimpleDocTemplate, Table

from .cv_ai import SECTION_TITLES


PDF_STYLE_VERSION = 3
SECTION_ORDER = ("summary", "projects", "skills", "experience", "education", "languages")
ENTRY_SECTIONS = {"projects", "experience", "education"}


def render_cv_pdf(content):
    profile = content["profile"]
    english = content.get("language") == "en"
    navy = colors.HexColor("#17345C")
    secondary = colors.HexColor("#555B65")
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer, pagesize=A4, title=f'CV - {profile["full_name"]}',
        # SimpleDocTemplate adds six points of frame padding inside each margin.
        leftMargin=19*mm-6, rightMargin=19*mm-6, topMargin=17*mm-6, bottomMargin=17*mm-6,
    )
    body = ParagraphStyle("Body", fontName="Helvetica", fontSize=10, leading=14, textColor=colors.HexColor("#202124"))
    name = ParagraphStyle("Name", parent=body, fontName="Helvetica-Bold", fontSize=21, leading=24.15,
                          textColor=colors.HexColor("#111111"), spaceAfter=3, keepWithNext=True)
    headline = ParagraphStyle("Headline", parent=body, fontName="Helvetica-Bold", fontSize=12, leading=16.8,
                              textColor=navy, spaceAfter=9, keepWithNext=True)
    contact = ParagraphStyle("Contact", parent=body, fontSize=9, leading=12.6, textColor=secondary, spaceAfter=18)
    date_style = ParagraphStyle("Date", parent=contact, alignment=TA_RIGHT, spaceAfter=0)
    skills_style = ParagraphStyle("Skills", parent=body, leading=16)
    section = ParagraphStyle(
        "Section", parent=body, fontName="Helvetica-Bold", fontSize=11, leading=15.4,
        textColor=navy, spaceBefore=14.25, keepWithNext=True,
    )
    entry_title = ParagraphStyle("Entry", parent=body, spaceBefore=6.75, spaceAfter=3)
    bullet = ParagraphStyle("Bullet", parent=body, leftIndent=15, bulletIndent=4, spaceAfter=3)
    story = []
    section_start = None

    def finish_section():
        if section_start is not None:
            story[section_start:] = [KeepTogether(story[section_start:])]

    def add(text, style=body):
        if text:
            story.append(Paragraph("<br/>".join(escape(line) for line in text.splitlines()), style))

    def add_heading(key):
        nonlocal section_start
        finish_section()
        section_start = len(story)
        labels = {
            "summary": ("Perfil profesional", "Professional profile"),
            "skills": ("Tecnologías", "Technologies"),
            "experience": ("Experiencia profesional", "Professional experience"),
        }
        add(labels.get(key, SECTION_TITLES[key])[english].upper(), section)
        rule = HRFlowable(width="100%", thickness=0.75, color=navy, spaceBefore=3.75, spaceAfter=7.5)
        rule.keepWithNext = True
        story.append(rule)

    def add_bullet(text):
        story.append(Paragraph('<bullet color="#17345C">•</bullet>' + escape(text), bullet))

    def link(url, label):
        if url.startswith(("https://", "http://", "mailto:")):
            return f'<a href={quoteattr(url)} color="#245A91">{escape(label)}</a>'
        return escape(label)

    def add_entry(title, details, has_description=False, period=""):
        markup = f'<b><font color="#171717">{escape(title)}</font></b>'
        for detail in filter(None, details):
            markup += f' <font color="#555B65">| {link(detail, detail)}</font>'
        header = Paragraph(markup, entry_title)
        if period:
            width = A4[0] - 38 * mm
            date_width = min(stringWidth(period, "Helvetica", 9) + 2, width * 0.4)
            header = Table([[header, Paragraph(escape(period), date_style)]],
                           colWidths=[width - date_width - 9, date_width + 9], splitInRow=1,
                           spaceBefore=6.75, spaceAfter=3,
                           style=[("VALIGN", (0, 0), (-1, -1), "TOP"),
                                  *[(side + "PADDING", (0, 0), (-1, -1), 0)
                                    for side in ("LEFT", "RIGHT", "TOP", "BOTTOM")],
                                  ("LEFTPADDING", (1, 0), (1, 0), 9)])
        header.keepWithNext = has_description
        story.append(header)

    add(profile["full_name"].upper(), name)
    add(profile.get("headline", ""), headline)
    contact_parts = []
    for key in ("location", "email", "phone"):
        if value := profile.get(key):
            contact_parts.append(link(f"mailto:{value}", value) if key == "email" else escape(value))
    for key, label in (("portfolio_url", "Portfolio"), ("linkedin_url", "LinkedIn"), ("github_url", "GitHub")):
        if url := profile.get(key):
            text = link(url, re.sub(r"^https?://", "", url, flags=re.IGNORECASE))
            contact_parts.append(f"{label}: {text}")
    if contact_parts:
        story.append(Paragraph("&nbsp;&nbsp;&nbsp; ".join(contact_parts), contact))

    if "text_sections" in content:
        for key in SECTION_ORDER:
            if not (value := content["text_sections"].get(key)):
                continue
            add_heading(key)
            if key not in ENTRY_SECTIONS:
                add(" · ".join(value.splitlines()) if key in {"skills", "languages"} else value,
                    skills_style if key == "skills" else body)
                continue
            lines = value.splitlines()
            for index, line in enumerate(lines):
                line = line.strip()
                if match := re.match(r"^[-*•]\s+(.*)", line):
                    add_bullet(match[1])
                elif line:
                    title, _, details = line.partition(" | ")
                    has_details = index + 1 < len(lines) and bool(re.match(r"^\s*[-*•]\s+", lines[index + 1]))
                    parts = details.split(" | ")
                    period = parts.pop() if re.fullmatch(r"(?:\d{1,2}/)?(?:19|20)\d\d(?:\s*[-–—]\s*(?:(?:\d{1,2}/)?\d{4}|present|actualidad|actual))?", parts[-1], re.I) else ""
                    add_entry(title, parts, has_details, period)
    else:
        if profile.get("summary"):
            add_heading("summary")
            add(profile["summary"])
        for key in SECTION_ORDER[1:]:
            if not (entries := content.get(key)):
                continue
            add_heading(key)
            if key in {"skills", "languages"}:
                add(" · ".join(entries), skills_style if key == "skills" else body)
                continue
            title_field = {"projects": "name", "experience": "role", "education": "qualification"}[key]
            for item in entries:
                description = [line.strip() for line in item.get("description", "").splitlines() if line.strip()]
                add_entry(item[title_field], [
                    item.get("company"), item.get("institution"), item.get("url"),
                ], bool(description), item.get("period"))
                for line in description:
                    add_bullet(re.sub(r"^[-*•]\s+", "", line))

    finish_section()
    document.build(story)
    return buffer.getvalue()
