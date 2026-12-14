"""Create downloadable, application-specific CV and interview guide documents."""

from __future__ import annotations

import html
import io
import re
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt, RGBColor
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    HRFlowable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

from . import matching


def _register_pdf_fonts() -> tuple[str, str]:
    regular_candidates = (
        Path("C:/Windows/Fonts/arial.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"),
    )
    bold_candidates = (
        Path("C:/Windows/Fonts/arialbd.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"),
    )
    regular = next((path for path in regular_candidates if path.is_file()), None)
    bold = next((path for path in bold_candidates if path.is_file()), None)
    if regular:
        try:
            try:
                pdfmetrics.getFont("EntretienSans")
            except KeyError:
                pdfmetrics.registerFont(TTFont("EntretienSans", str(regular)))
                if bold:
                    pdfmetrics.registerFont(TTFont("EntretienSans-Bold", str(bold)))
                pdfmetrics.registerFontFamily(
                    "EntretienSans", normal="EntretienSans",
                    bold="EntretienSans-Bold" if bold else "EntretienSans",
                    italic="EntretienSans", boldItalic="EntretienSans-Bold" if bold else "EntretienSans",
                )
            return "EntretienSans", "EntretienSans-Bold" if bold else "EntretienSans"
        except Exception:
            pass
    return "Helvetica", "Helvetica-Bold"


def _clean_text(value) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(value or ""))


def _list(value) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        return [_clean_text(line.strip(" •\t-")) for line in value.splitlines() if line.strip(" •\t-")]
    return [_clean_text(item).strip() for item in value if str(item).strip()]


def _cv_sections(profil: dict, offre: dict) -> dict:
    skills = _list(profil.get("competences"))
    result = matching.scorer(profil, offre)
    common = result.get("competences_communes", [])
    common_keys = {skill.casefold() for skill in common}
    prioritized = [skill for skill in skills if skill.casefold() in common_keys]
    remaining = [skill for skill in skills if skill.casefold() not in common_keys]
    return {
        "common": prioritized,
        "remaining": remaining,
        "experiences": _list(profil.get("experiences")),
        "formation": _list(profil.get("formation")),
        "langues": _list(profil.get("langues")),
    }


def creer_cv_word(profil: dict, offre: dict, email: str = "") -> bytes:
    doc = Document()
    section = doc.sections[0]
    section.top_margin = Inches(0.62)
    section.bottom_margin = Inches(0.62)
    section.left_margin = Inches(0.72)
    section.right_margin = Inches(0.72)

    normal = doc.styles["Normal"]
    normal.font.name = "Aptos"
    normal.font.size = Pt(10)
    normal.font.color.rgb = RGBColor(40, 52, 47)
    normal.paragraph_format.space_after = Pt(3)
    for style_name in ("Heading 1", "Heading 2"):
        style = doc.styles[style_name]
        style.font.name = "Aptos Display"
        style.font.color.rgb = RGBColor(30, 91, 68)
        style.font.bold = True
        style.font.size = Pt(12 if style_name == "Heading 1" else 10.5)
        style.paragraph_format.space_before = Pt(10)
        style.paragraph_format.space_after = Pt(4)

    name = _clean_text(profil.get("nom") or "Candidat(e)")
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run(str(name))
    run.bold = True
    run.font.name = "Aptos Display"
    run.font.size = Pt(23)
    run.font.color.rgb = RGBColor(22, 62, 48)

    contact = " · ".join(_clean_text(value) for value in (email, profil.get("pref_ville")) if value)
    if contact:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_after = Pt(8)
        run = p.add_run(contact)
        run.font.size = Pt(9)
        run.font.color.rgb = RGBColor(92, 100, 94)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(3)
    run = p.add_run(f"CV ciblé · {_clean_text(offre.get('titre') or 'Offre')}")
    run.bold = True
    run.font.size = Pt(12)
    doc.add_paragraph(f"{_clean_text(offre.get('entreprise'))} · {_clean_text(offre.get('ville'))}".strip(" ·"))

    data = _cv_sections(profil, offre)

    def add_section(title: str, values: list[str]) -> None:
        if not values:
            return
        doc.add_heading(title, level=1)
        for value in values:
            p = doc.add_paragraph(style="List Bullet")
            p.paragraph_format.space_after = Pt(2)
            p.add_run(_clean_text(value))

    add_section("Compétences correspondant à l’offre", data["common"])
    add_section("Autres compétences du profil", data["remaining"])
    add_section("Expériences", data["experiences"])
    add_section("Formation", data["formation"])
    add_section("Langues", data["langues"])

    if not any(data[key] for key in ("common", "remaining", "experiences", "formation", "langues")):
        source_text = str(profil.get("cv_texte") or "").strip()
        if source_text:
            doc.add_heading("Informations extraites du CV source", level=1)
            for line in source_text.splitlines():
                line = line.strip()
                if line:
                    doc.add_paragraph(_clean_text(line))
        else:
            doc.add_paragraph("Complétez votre profil pour enrichir ce CV avec vos expériences et votre formation.")

    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    note = footer.add_run("Document réorganisé à partir des informations du profil · aucune compétence ni expérience ajoutée")
    note.font.size = Pt(8)
    note.font.color.rgb = RGBColor(92, 100, 94)

    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def creer_guide_pdf(profil: dict, offre: dict, guide: str, matching_data: dict | None = None,
                    entretien: dict | None = None) -> bytes:
    out = io.BytesIO()
    doc = SimpleDocTemplate(
        out, pagesize=A4,
        rightMargin=19 * mm, leftMargin=19 * mm,
        topMargin=20 * mm, bottomMargin=18 * mm,
        title=f"Guide d'entretien — {offre.get('titre') or 'Candidature'}",
        author="Entretien garanti",
    )
    base = getSampleStyleSheet()
    regular_font, bold_font = _register_pdf_fonts()
    title_style = ParagraphStyle(
        "GuideTitle", parent=base["Title"], fontName=bold_font,
        fontSize=23, leading=28, textColor=colors.HexColor("#163e30"),
        alignment=TA_LEFT, spaceAfter=5 * mm,
    )
    subtitle_style = ParagraphStyle(
        "GuideSubtitle", parent=base["Normal"], fontName=regular_font,
        fontSize=10, leading=15, textColor=colors.HexColor("#5c645e"),
        spaceAfter=4 * mm,
    )
    heading_style = ParagraphStyle(
        "GuideHeading", parent=base["Heading2"], fontName=bold_font,
        fontSize=13, leading=17, textColor=colors.HexColor("#1f5c45"),
        spaceBefore=5 * mm, spaceAfter=2 * mm,
    )
    body_style = ParagraphStyle(
        "GuideBody", parent=base["BodyText"], fontName=regular_font,
        fontSize=9.5, leading=14, textColor=colors.HexColor("#28342f"),
        spaceAfter=2.2 * mm,
    )
    small_style = ParagraphStyle(
        "GuideSmall", parent=body_style, fontSize=8.5,
        textColor=colors.HexColor("#5c645e"),
    )

    esc = lambda value: html.escape(_clean_text(value), quote=False)
    story = [
        Paragraph("Guide de préparation", title_style),
        Paragraph(f"{esc(offre.get('titre'))} · {esc(offre.get('entreprise'))} · Préparé pour {esc(profil.get('nom') or 'le candidat')}", subtitle_style),
        HRFlowable(width="100%", thickness=1, color=colors.HexColor("#d7cebb"), spaceAfter=4 * mm),
    ]

    if entretien:
        details = []
        if entretien.get("entretien_date"):
            details.append(("Date et heure", entretien["entretien_date"]))
        if entretien.get("entretien_lieu"):
            details.append(("Lieu ou lien", entretien["entretien_lieu"]))
        if entretien.get("entretien_notes"):
            details.append(("Consignes", entretien["entretien_notes"]))
        if details:
            story.append(Paragraph("Informations du rendez-vous", heading_style))
            rows = [[Paragraph(f"<b>{esc(label)}</b>", body_style), Paragraph(esc(value), body_style)] for label, value in details]
            table = Table(rows, colWidths=[37 * mm, 125 * mm], hAlign="LEFT")
            table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#e7efe9")),
                ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#d7cebb")),
                ("INNERGRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#d7cebb")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]))
            story.extend([table, Spacer(1, 3 * mm)])

    matching_data = matching_data or matching.scorer(profil, offre)
    required = matching_data.get("competences_requises", [])
    missing = matching_data.get("competences_manquantes", [])
    common = matching_data.get("competences_communes", [])
    if required:
        story.append(Paragraph("Compétences de l’offre à préparer", heading_style))
        story.append(Paragraph("Maîtrisées dans votre profil : " + (", ".join(map(esc, common)) or "aucune identifiée") + ".", body_style))
        if missing:
            story.append(Paragraph("À revoir ou à présenter honnêtement comme un axe de progression : " + ", ".join(map(esc, missing)) + ".", body_style))
        else:
            story.append(Paragraph("Votre profil couvre les compétences détectées dans cette annonce. Préparez un exemple concret pour chacune.", body_style))

    story.append(Paragraph("Questions et pistes de préparation", heading_style))
    cleaned = re.sub(r"\*\*(.*?)\*\*", r"\1", guide or "")
    for line in cleaned.splitlines():
        line = _clean_text(line).strip()
        if not line:
            story.append(Spacer(1, 1.2 * mm))
            continue
        if re.match(r"^\d+[.)]\s*", line):
            line = re.sub(r"^(\d+[.)])\s*", r"<b>\1</b> ", esc(line))
        else:
            line = esc(line)
        story.append(Paragraph(line, body_style))

    story.extend([
        Spacer(1, 3 * mm),
        HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#d7cebb"), spaceBefore=2 * mm, spaceAfter=2 * mm),
        Paragraph("Avant l’entretien : relisez l’offre, préparez des exemples réels tirés de votre parcours et vérifiez le lien ou l’adresse du rendez-vous. Ce guide s’appuie sur les éléments disponibles dans votre profil ; n’ajoutez aucun fait que vous ne pouvez justifier.", small_style),
    ])

    def draw_page(canvas, document):
        canvas.saveState()
        canvas.setFont(regular_font, 8)
        canvas.setFillColor(colors.HexColor("#5c645e"))
        canvas.drawString(19 * mm, 10 * mm, "Entretien garanti · Guide personnel")
        canvas.drawRightString(A4[0] - 19 * mm, 10 * mm, f"Page {document.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=draw_page, onLaterPages=draw_page)
    return out.getvalue()


def preparer_donnees_cv(profil: dict, offre: dict | None = None, email: str = "") -> dict:
    """Structure les sections du CV à partir du profil sans jamais inventer de faits."""
    infos_raw = profil.get("infos_personnelles")
    infos = infos_raw if isinstance(infos_raw, dict) else {}

    nom = _clean_text(infos.get("nom") or profil.get("nom") or "Candidat(e)")
    mail = _clean_text(infos.get("email") or email)
    telephone = _clean_text(infos.get("telephone") or "")
    ville = _clean_text(infos.get("ville") or profil.get("pref_ville") or "")
    linkedin = _clean_text(infos.get("linkedin") or "")
    github = _clean_text(infos.get("github") or "")

    skills = _list(profil.get("competences"))
    soft_skills = _list(profil.get("competences_comportementales"))
    soft_keys = {s.casefold() for s in soft_skills}
    tech_skills = [s for s in skills if s.casefold() not in soft_keys]

    if offre:
        match_res = matching.scorer(profil, offre)
        common_keys = {s.casefold() for s in match_res.get("competences_communes", [])}
        prioritaires = [s for s in tech_skills if s.casefold() in common_keys]
        autres_tech = [s for s in tech_skills if s.casefold() not in common_keys]
        tech_ordered = prioritaires + autres_tech
    else:
        prioritaires = []
        tech_ordered = tech_skills

    titre_cible = _clean_text(
        (offre or {}).get("titre") or profil.get("pref_poste") or "Profil Professionnel"
    )
    resume = _clean_text(profil.get("resume") or "").strip()
    if not resume and (profil.get("experiences") or profil.get("formation")):
        bits = []
        if profil.get("pref_poste"):
            bits.append(f"Candidat(e) orienté(e) {profil.get('pref_poste')}")
        if tech_ordered:
            bits.append(f"compétences clés : {', '.join(tech_ordered[:5])}")
        resume = ". ".join(bits) + ("." if bits else "")

    return {
        "nom": nom,
        "titre_cible": titre_cible,
        "offre_entreprise": _clean_text((offre or {}).get("entreprise") or ""),
        "contacts": [x for x in (mail, telephone, ville, linkedin, github) if x],
        "resume": resume,
        "competences_prioritaires": prioritaires,
        "competences_techniques": tech_ordered,
        "competences_comportementales": soft_skills,
        "experiences": _list(profil.get("experiences")),
        "formations": _list(profil.get("formation")),
        "projets": _list(profil.get("projets")),
        "certifications": _list(profil.get("certifications")),
        "langues": _list(profil.get("langues")),
    }


def creer_cv_pdf(profil: dict, offre: dict | None = None, email: str = "") -> bytes:
    """Génère un CV PDF moderne et structuré à partir du profil (adapté à l'offre si fournie)."""
    data = preparer_donnees_cv(profil, offre, email=email)
    out = io.BytesIO()
    doc = SimpleDocTemplate(
        out,
        pagesize=A4,
        rightMargin=16 * mm,
        leftMargin=16 * mm,
        topMargin=14 * mm,
        bottomMargin=16 * mm,
        title=f"CV — {data['nom']}",
        author="Entretien garanti",
    )
    base = getSampleStyleSheet()
    regular_font, bold_font = _register_pdf_fonts()
    esc = lambda value: html.escape(_clean_text(value), quote=False)

    name_style = ParagraphStyle(
        "CvName", parent=base["Title"], fontName=bold_font,
        fontSize=20, leading=24, textColor=colors.white, alignment=TA_LEFT, spaceAfter=2,
    )
    role_style = ParagraphStyle(
        "CvRole", parent=base["Normal"], fontName=regular_font,
        fontSize=11, leading=14, textColor=colors.HexColor("#d8ece2"), spaceAfter=4,
    )
    contact_style = ParagraphStyle(
        "CvContact", parent=base["Normal"], fontName=regular_font,
        fontSize=8.8, leading=12, textColor=colors.HexColor("#eef6f1"),
    )
    section_style = ParagraphStyle(
        "CvSection", parent=base["Heading2"], fontName=bold_font,
        fontSize=11.5, leading=15, textColor=colors.HexColor("#163e30"),
        spaceBefore=4.5 * mm, spaceAfter=1.8 * mm,
    )
    body_style = ParagraphStyle(
        "CvBody", parent=base["BodyText"], fontName=regular_font,
        fontSize=9.4, leading=13.5, textColor=colors.HexColor("#26302b"), spaceAfter=1.5 * mm,
    )
    bullet_style = ParagraphStyle(
        "CvBullet", parent=body_style, leftIndent=10, firstLineIndent=-8, spaceAfter=1.2 * mm,
    )
    footer_note_style = ParagraphStyle(
        "CvFooter", parent=body_style, fontSize=8, textColor=colors.HexColor("#66726b"),
    )

    subtitle = data["titre_cible"]
    if data["offre_entreprise"]:
        subtitle += f" · Ciblé pour {data['offre_entreprise']}"

    header_rows = [
        [Paragraph(esc(data["nom"]), name_style)],
        [Paragraph(esc(subtitle), role_style)],
        [Paragraph(esc(" · ".join(data["contacts"]) or "Profil Entretien garanti"), contact_style)],
    ]
    header_table = Table(header_rows, colWidths=[178 * mm])
    header_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#163e30")),
                ("LEFTPADDING", (0, 0), (-1, -1), 14),
                ("RIGHTPADDING", (0, 0), (-1, -1), 14),
                ("TOPPADDING", (0, 0), (0, 0), 12),
                ("BOTTOMPADDING", (0, -1), (-1, -1), 12),
            ]
        )
    )

    story = [header_table, Spacer(1, 3 * mm)]

    def add_section_heading(title: str) -> None:
        story.append(Paragraph(esc(title.upper()), section_style))
        story.append(HRFlowable(width="100%", thickness=0.8, color=colors.HexColor("#cfe0d6"), spaceAfter=2 * mm))

    if data["resume"]:
        add_section_heading("Profil professionnel")
        story.append(Paragraph(esc(data["resume"]), body_style))

    if data["competences_techniques"] or data["competences_comportementales"]:
        add_section_heading("Compétences")
        if data["competences_prioritaires"]:
            story.append(
                Paragraph(
                    f"<b>En lien direct avec l'offre :</b> {esc(', '.join(data['competences_prioritaires']))}",
                    body_style,
                )
            )
        remaining_tech = [s for s in data["competences_techniques"] if s not in data["competences_prioritaires"]]
        if remaining_tech:
            label = "Autres compétences techniques" if data["competences_prioritaires"] else "Compétences techniques"
            story.append(Paragraph(f"<b>{label} :</b> {esc(', '.join(remaining_tech))}", body_style))
        if data["competences_comportementales"]:
            story.append(
                Paragraph(
                    f"<b>Compétences comportementales :</b> {esc(', '.join(data['competences_comportementales']))}",
                    body_style,
                )
            )

    for title, key in (
        ("Expériences professionnelles", "experiences"),
        ("Formations & diplômes", "formations"),
        ("Projets réalisés", "projets"),
        ("Certifications", "certifications"),
    ):
        items = data[key]
        if items:
            add_section_heading(title)
            for item in items:
                story.append(Paragraph(f"• {esc(item)}", bullet_style))

    if data["langues"]:
        add_section_heading("Langues")
        story.append(Paragraph(esc(" · ".join(data["langues"])), body_style))

    story.extend(
        [
            Spacer(1, 4 * mm),
            HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#dfe5e1"), spaceAfter=2 * mm),
            Paragraph(
                "CV généré à partir des informations vérifiées de votre profil Entretien garanti — aucune expérience ni compétence inventée.",
                footer_note_style,
            ),
        ]
    )

    def draw_page(canvas, document):
        canvas.saveState()
        canvas.setFont(regular_font, 8)
        canvas.setFillColor(colors.HexColor("#66726b"))
        canvas.drawString(16 * mm, 9 * mm, f"{data['nom']} · CV")
        canvas.drawRightString(A4[0] - 16 * mm, 9 * mm, f"Page {document.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=draw_page, onLaterPages=draw_page)
    return out.getvalue()


def creer_cv_preview_html(profil: dict, offre: dict | None = None, email: str = "") -> str:
    """Retourne un aperçu HTML fidèle du template CV avant téléchargement PDF."""
    data = preparer_donnees_cv(profil, offre, email=email)
    esc = lambda value: html.escape(_clean_text(value), quote=True)
    subtitle = data["titre_cible"] + (f" · Ciblé pour {data['offre_entreprise']}" if data["offre_entreprise"] else "")

    def render_list(title: str, items: list[str]) -> str:
        if not items:
            return ""
        lis = "".join(f"<li>{esc(x)}</li>" for x in items)
        return f"<section><h2>{esc(title)}</h2><ul>{lis}</ul></section>"

    prio = set(data["competences_prioritaires"])
    tech_chips = "".join(
        f"<span class='chip {'chip-match' if s in prio else ''}'>{esc(s)}</span>"
        for s in data["competences_techniques"]
    )
    soft_chips = "".join(
        f"<span class='chip chip-soft'>{esc(s)}</span>"
        for s in data["competences_comportementales"]
    )

    return f"""<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="utf-8" />
<style>
  body {{ margin: 0; padding: 20px; background: #f2f4f2; font-family: 'Segoe UI', Arial, sans-serif; color: #222d28; }}
  .cv-sheet {{ max-width: 780px; margin: 0 auto; background: #fff; border-radius: 10px; overflow: hidden; box-shadow: 0 8px 24px rgba(18, 40, 30, 0.1); }}
  .cv-head {{ background: #163e30; color: #fff; padding: 24px 28px; }}
  .cv-head h1 {{ margin: 0 0 4px; font-size: 24px; }}
  .cv-role {{ color: #d8ece2; font-size: 14px; margin-bottom: 8px; }}
  .cv-contacts {{ color: #eef6f1; font-size: 12.5px; opacity: 0.92; }}
  .cv-body {{ padding: 20px 28px 26px; }}
  section {{ margin-bottom: 16px; }}
  h2 {{ font-size: 12.5px; letter-spacing: 0.08em; text-transform: uppercase; color: #163e30; border-bottom: 1px solid #cfe0d6; padding-bottom: 4px; margin: 0 0 8px; }}
  p, li {{ font-size: 13.5px; line-height: 1.5; }}
  ul {{ margin: 0; padding-left: 18px; }}
  .chips {{ display: flex; flex-wrap: wrap; gap: 6px; }}
  .chip {{ display: inline-block; padding: 4px 10px; border-radius: 999px; background: #eef2ef; font-size: 12.5px; }}
  .chip-match {{ background: #d6efe2; color: #134a34; font-weight: 600; }}
  .chip-soft {{ background: #f3ede2; color: #5b4621; }}
  .cv-foot {{ font-size: 11.5px; color: #66726b; border-top: 1px solid #e5eae7; padding-top: 10px; margin-top: 16px; }}
</style>
</head>
<body>
  <article class="cv-sheet">
    <header class="cv-head">
      <h1>{esc(data['nom'])}</h1>
      <div class="cv-role">{esc(subtitle)}</div>
      <div class="cv-contacts">{esc(' · '.join(data['contacts']) or 'Profil Entretien garanti')}</div>
    </header>
    <div class="cv-body">
      {f"<section><h2>Profil professionnel</h2><p>{esc(data['resume'])}</p></section>" if data['resume'] else ""}
      {f"<section><h2>Compétences</h2><div class='chips'>{tech_chips}{soft_chips}</div></section>" if (tech_chips or soft_chips) else ""}
      {render_list("Expériences professionnelles", data["experiences"])}
      {render_list("Formations & diplômes", data["formations"])}
      {render_list("Projets réalisés", data["projets"])}
      {render_list("Certifications", data["certifications"])}
      {f"<section><h2>Langues</h2><p>{esc(' · '.join(data['langues']))}</p></section>" if data['langues'] else ""}
      <div class="cv-foot">CV structuré à partir de votre profil — aucune expérience ni compétence ajoutée.</div>
    </div>
  </article>
</body>
</html>"""
