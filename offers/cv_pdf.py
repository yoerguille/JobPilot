import re
from io import BytesIO
from xml.sax.saxutils import escape, quoteattr

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Table

from .cv_ai import SECTION_TITLES
from .cv_strategy import ORDER, project_name, section_order


PDF_STYLE_VERSION = 4
ENTRY_SECTIONS = {"projects", "experience", "education"}
STYLES = {
    "professional": ("#173B63", "Helvetica-Bold", 24),
    "tech": ("#006B62", "Helvetica-Bold", 25),
    "minimal": ("#232323", "Times-Bold", 27),
}
MONTH_YEAR = r"(?:(?:\d{1,2}/|[^\W\d_]{3,10}\.?\s+(?:de\s+)?))?(?:19|20)\d{2}"
PERIOD = re.compile(rf"{MONTH_YEAR}(?:\s*[-–—]\s*(?:{MONTH_YEAR}|present|actualidad|actual|current))?", re.I)


def skill_rows(lines, english):
    groups = [
        ("Desarrollo", "Development", r"python|java|typescript|django|flask|fastapi|react|php|backend|rest|html|css"),
        ("Datos", "Data", r"sql|mongo|excel|power bi|datos|data|pandas|redis"),
        ("Herramientas", "Tools", r"git|docker|jira|linux|n8n|crm|erp|aws|postman|pytest"),
        ("Otras competencias", "Other skills", r"."),
    ]
    rows = {}
    for line in filter(None, map(str.strip, lines)):
        for es, en, pattern in groups:
            if re.search(pattern, line, re.I):
                rows.setdefault(en if english else es, []).append(escape(line))
                break
    if len(rows) < 2 or len(lines) < 5:
        return [" · ".join(escape(line) for line in lines)]
    return [f"<b>{label}</b> &nbsp; {' · '.join(items)}" for label, items in rows.items()]


def render_cv_pdf(content):
    """Prefer comfortable spacing. Only tighten it when doing so saves a page."""
    layout = content.get("layout", {})
    best, pages = _build_pdf(content, 1)
    if pages > 1:
        for density in (.85, .7):
            compact, count = _build_pdf(content, density)
            if count < pages:
                best, pages = compact, count
                if pages == 1:
                    break
            if layout.get("length") == "extended" and pages > 2:
                break
    return best


def _build_pdf(content, density):
    layout = content.get("layout", {})
    template = layout.get("template", "professional")
    accent, title_font, size = STYLES[template]
    margin = (10 + 7 * density) * mm
    profile = content["profile"]
    english = content.get("language") == "en"
    ink = colors.HexColor(accent)
    secondary = colors.HexColor("#555B65")
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer, pagesize=A4, invariant=1, title=f'CV - {profile["full_name"]}',
        # SimpleDocTemplate adds six points of frame padding inside each margin.
        leftMargin=19*mm-6, rightMargin=19*mm-6, topMargin=margin-6, bottomMargin=margin-6,
    )
    body = ParagraphStyle("Body", fontName="Helvetica", fontSize=10, leading=9 + 5*density,
                          allowOrphans=False, allowWidows=False, textColor=colors.HexColor("#202124"))
    name = ParagraphStyle("Name", parent=body, fontName=title_font, fontSize=size, leading=size+3,
                          textColor=colors.HexColor("#111111"), spaceAfter=3, keepWithNext=True)
    headline = ParagraphStyle("Headline", parent=body, fontName="Helvetica-Bold", fontSize=12, leading=16.8,
                              textColor=ink, spaceAfter=6*density, keepWithNext=True)
    contact = ParagraphStyle("Contact", parent=body, fontSize=9, leading=12.6, textColor=secondary, spaceAfter=5*density)
    date_style = ParagraphStyle("Date", parent=contact, alignment=TA_RIGHT, spaceAfter=0)
    skills_style = ParagraphStyle("Skills", parent=body, leading=10 + 6*density)
    section = ParagraphStyle(
        "Section", parent=body, fontName="Courier-Bold" if template == "tech" else title_font, fontSize=11, leading=14,
        textColor=ink, spaceBefore=14*density, spaceAfter=5*density, keepWithNext=True,
    )
    entry_title = ParagraphStyle("Entry", parent=body, spaceBefore=6*density, spaceAfter=3*density)
    bullet = ParagraphStyle("Bullet", parent=body, leftIndent=15, bulletIndent=4, spaceAfter=3*density)
    story = []
    def add(text, style=body):
        if text:
            story.append(Paragraph("<br/>".join(escape(line) for line in text.splitlines()), style))

    def add_heading(key):
        labels = {
            "summary": ("Perfil profesional", "Professional profile"),
            "skills": ("Competencias", "Skills"),
            "experience": ("Experiencia profesional", "Professional experience"),
        }
        label = labels.get(key, SECTION_TITLES[key])[english]
        add(label if template == "minimal" else label.upper(), section)
        if template != "minimal":
            rule = HRFlowable(width="100%" if template == "professional" else 32, hAlign="LEFT",
                              thickness=.6 if template == "professional" else 2, color=ink, spaceAfter=6*density)
            rule.keepWithNext = True
            story.append(rule)

    def add_bullet(text):
        story.append(Paragraph(f'<bullet color="{accent}">•</bullet>' + escape(text), bullet))

    def link(url, label):
        if url.startswith(("https://", "http://", "mailto:")):
            return f'<a href={quoteattr(url)} color="{accent}">{escape(label)}</a>'
        return escape(label)

    def add_entry(title, details, has_description=False, period=""):
        markup = f'<b><font color="#171717">{escape(title)}</font></b>'
        for detail in filter(None, details):
            label = ("View project" if english else "Ver proyecto") if detail.startswith(("http://", "https://")) else detail
            markup += f' <font color="#555B65"> · {link(detail, label)}</font>'
        header = Paragraph(markup, entry_title)
        if period:
            width = A4[0] - 38 * mm
            date_width = min(stringWidth(period, "Helvetica", 9) + 2, width * 0.4)
            header = Table([[header, Paragraph(escape(period), date_style)]],
                           colWidths=[width - date_width - 9, date_width + 9], splitInRow=1,
                           spaceBefore=6*density, spaceAfter=3*density,
                           style=[("VALIGN", (0, 0), (-1, -1), "TOP"),
                                  *[(side + "PADDING", (0, 0), (-1, -1), 0)
                                    for side in ("LEFT", "RIGHT", "TOP", "BOTTOM")],
                                  ("LEFTPADDING", (1, 0), (1, 0), 9)])
        header.keepWithNext = has_description
        story.append(header)

    if template == "tech":
        story.append(HRFlowable(width="100%", thickness=3, color=ink, spaceAfter=11))
    add(profile["full_name"], name)
    add(profile.get("headline", ""), headline)
    contact_parts = []
    for key in ("location", "email", "phone"):
        if value := profile.get(key):
            contact_parts.append(link(f"mailto:{value}", value) if key == "email" else escape(value))
    for key, label in (("portfolio_url", "Portfolio"), ("linkedin_url", "LinkedIn"), ("github_url", "GitHub")):
        if url := profile.get(key):
            contact_parts.append(link(url, label))
    if contact_parts:
        story.append(Paragraph(" &nbsp;·&nbsp; ".join(contact_parts), contact))

    if "text_sections" in content:
        for key in section_order(layout):
            if not (value := content["text_sections"].get(key)):
                continue
            add_heading(key)
            if key not in ENTRY_SECTIONS:
                if key == "skills":
                    for row in skill_rows(value.splitlines(), english):
                        story.append(Paragraph(row, skills_style))
                else:
                    add((" · " if key == "languages" else " ").join(value.splitlines()))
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
                    period = parts.pop() if PERIOD.fullmatch(parts[-1]) else ""
                    if key == "projects" and (url := content.get("project_links", {}).get(project_name(title))):
                        if url not in parts:
                            parts.append(url)
                    add_entry(title, parts, has_details, period)
    else:
        if profile.get("summary"):
            add_heading("summary")
            add(profile["summary"])
        for key in ORDER[1:]:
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

    document.build(story)
    return buffer.getvalue(), document.page
