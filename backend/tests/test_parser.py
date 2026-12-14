from pathlib import Path

import pytest
from docx import Document
from reportlab.pdfgen import canvas

from app.services import llm
from app.services.parser import extraire_texte, structurer


SAMPLE_CVS_DIR = Path(__file__).resolve().parents[1] / "data" / "sample_cvs"

CV = """
Sara El Amrani
Développeuse junior
sara@example.com | +212 6 12 34 56 78 | Casablanca

RÉSUMÉ
Développeuse Python passionnée par les APIs et les données.

FORMATION
Licence informatique, Université Hassan II, 2024

EXPÉRIENCES
Stage de 6 mois : APIs Python FastAPI et SQL chez Atlas Data Labs

COMPÉTENCES
Python, FastAPI, SQL, Git, Docker, Excel

COMPÉTENCES COMPORTEMENTALES
Communication, Travail d'équipe

PROJETS
Plateforme de suivi de candidatures avec FastAPI et React

CERTIFICATIONS
Oracle SQL Foundations

LANGUES
Français, Arabe, Anglais
"""

EXPECTED_SAMPLE_CVS = [
    ("cv_sara.docx", "python", "Licence", "Atlas Data Labs"),
    ("cv_youssef_benali.docx", "power bi", "Master data", "Power BI"),
    ("cv_imane_kadiri.docx", "react", "MIAGE", "React"),
    ("cv_omar_tazi.docx", "linux", "DUT", "Support"),
    ("cv_nadia_senhaji.docx", "seo", "marketing", "Canva"),
    ("cv_mehdi_lahlou.docx", "spring", "ingénieur", "Spring"),
    ("cv_fatima_zahra_ouazzani.docx", "figma", "design", "Figma"),
    ("cv_anas_chraibi.docx", "python", "cybersécurité", "Linux"),
    ("cv_salma_berrada.docx", "seo", "LEA", "WordPress"),
    ("cv_karim_el_fassi.docx", "excel", "gestion", "Sage"),
    ("cv_hajar_mouline.docx", "flutter", "informatique", "Flutter"),
    ("cv_reda_amrani.docx", "scrum", "Master SI", "Agile"),
]


def test_structurer_sections():
    p = structurer(CV, utiliser_llm=False)
    assert any("python" == c.lower() for c in p["competences"])
    assert p["experiences"]
    assert p["formation"]
    assert p["projets"]
    assert p["certifications"]
    assert p["resume"]
    assert p["infos_personnelles"]["email"] == "sara@example.com"
    assert any("français" == x.lower() for x in p["langues"])
    assert "Atlas" in p["cv_texte"]


def test_docx_roundtrip(tmp_path: Path):
    path = tmp_path / "cv.docx"
    doc = Document()
    for line in CV.strip().splitlines():
        doc.add_paragraph(line)
    doc.save(path)
    texte = extraire_texte(path)
    p = structurer(texte, utiliser_llm=False)
    assert "FastAPI" in p["cv_texte"] or "fastapi" in p["cv_texte"].lower()


@pytest.mark.parametrize(
    "filename, expected_skill, expected_form, expected_exp",
    EXPECTED_SAMPLE_CVS,
)
def test_sample_docx_corpus(
    filename: str, expected_skill: str, expected_form: str, expected_exp: str
):
    path = SAMPLE_CVS_DIR / filename
    assert path.exists(), f"CV manquant : {path}"
    texte = extraire_texte(path)
    assert texte.strip()

    parsed = structurer(texte, utiliser_llm=False)
    skills_lower = [c.lower() for c in parsed["competences"]]
    assert any(expected_skill in s for s in skills_lower)
    assert any(expected_form.lower() in f.lower() for f in parsed["formation"])
    assert any(expected_exp.lower() in e.lower() for e in parsed["experiences"])
    assert {"français", "arabe", "anglais"}.issubset(
        {lang.lower() for lang in parsed["langues"]}
    )


def test_sample_txt_cv():
    path = SAMPLE_CVS_DIR / "cv_sara.txt"
    assert path.exists()
    parsed = structurer(path.read_text(encoding="utf-8"), utiliser_llm=False)
    skills_lower = [c.lower() for c in parsed["competences"]]
    assert "python" in skills_lower
    assert "fastapi" in skills_lower


def test_pdf_roundtrip(tmp_path: Path):
    path = tmp_path / "cv_test.pdf"
    pdf = canvas.Canvas(str(path))
    y = 780
    for line in CV.strip().splitlines():
        pdf.drawString(50, y, line)
        y -= 18
    pdf.save()

    texte = extraire_texte(path)
    parsed = structurer(texte, utiliser_llm=False)
    skills_lower = [c.lower() for c in parsed["competences"]]
    assert "python" in skills_lower
    assert "docker" in skills_lower
    assert parsed["experiences"]
    assert parsed["formation"]


def test_structurer_avec_llm_et_fallback(monkeypatch):
    monkeypatch.setattr(
        llm,
        "extraire_cv_json",
        lambda txt: {
            "infos_personnelles": {
                "nom": "Sara El Amrani",
                "email": "sara@example.com",
                "telephone": "+212 6 12 34 56 78",
                "ville": "Casablanca",
                "linkedin": "",
                "github": "",
            },
            "resume": "Ingénieure Python orientée données.",
            "competences_techniques": ["Python", "FastAPI", "PostgreSQL"],
            "competences_comportementales": ["Communication", "Rigueur"],
            "experiences": ["Stage API Python chez Atlas Data Labs"],
            "formations": ["Licence informatique 2024"],
            "certifications": ["AWS Cloud Practitioner"],
            "langues": ["Français", "Anglais"],
            "projets": ["Moteur de matching TF-IDF"],
        },
    )
    res_llm = structurer(CV, utiliser_llm=True)
    assert res_llm["parse_source"] == "llm"
    assert "PostgreSQL" in res_llm["competences_techniques"]
    assert "Rigueur" in res_llm["competences_comportementales"]
    assert res_llm["certifications"] == ["AWS Cloud Practitioner"]
    assert res_llm["projets"] == ["Moteur de matching TF-IDF"]

    monkeypatch.setattr(llm, "extraire_cv_json", lambda txt: None)
    res_heur = structurer(CV, utiliser_llm=True)
    assert res_heur["parse_source"] == "heuristique"
    assert "Oracle SQL Foundations" in res_heur["certifications"]


def test_unsupported_extension_raises(tmp_path: Path):
    path = tmp_path / "cv.txt"
    path.write_text("Python SQL", encoding="utf-8")
    with pytest.raises(ValueError, match="PDF et DOCX"):
        extraire_texte(path)
