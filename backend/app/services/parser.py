"""Extraction et structuration de CV (PDF / DOCX) : LLM avec repli heuristique."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from .matching import extraire_competences, normaliser_competence

logger = logging.getLogger(__name__)

COMP_HEADERS = re.compile(
    r"^(compétences(?: techniques)?|competences(?: techniques)?|"
    r"technical skills?|skills|savoir[- ]faire|technologies|outils)\s*:?\s*$",
    re.I,
)
SOFT_COMP_HEADERS = re.compile(
    r"^(compétences comportementales|soft skills?|qualités|atouts)\s*:?\s*$",
    re.I,
)
EXP_HEADERS = re.compile(
    r"^(expériences?(?: professionnelles?)?|experiences?(?: professionnelles?)?|"
    r"professional experience|work experience|employment history|"
    r"parcours professionnel|emploi)\s*:?\s*$",
    re.I,
)
FORM_HEADERS = re.compile(
    r"^(formations?|éducation|education|academic background|"
    r"diplômes?|cursus|études|qualifications)\s*:?\s*$",
    re.I,
)
CERT_HEADERS = re.compile(
    r"^(certifications?|certificats?|diplômes complémentaires)\s*:?\s*$",
    re.I,
)
PROJ_HEADERS = re.compile(
    r"^(projets?(?: réalisés?| académiques?| personnels?)?|projects?)\s*:?\s*$",
    re.I,
)
LANG_HEADERS = re.compile(
    r"^(langues|languages)\s*:?\s*$",
    re.I,
)
RESUME_HEADERS = re.compile(
    r"^(résumé(?: professionnel)?|profil(?: professionnel)?|profile|à propos|about|summary|objectif)\s*:?\s*$",
    re.I,
)
OTHER_HEADERS = re.compile(
    r"^(additional information|informations complémentaires|"
    r"centres d.intérêt|interests|loisirs|contact|references|références)\s*:?\s*$",
    re.I,
)

SKILL_CATEGORIES = {
    "programming",
    "programming languages",
    "machine learning",
    "bi & data engineering",
    "data engineering",
    "data analysis",
    "libraries",
    "concepts",
    "tools",
    "frameworks",
    "databases",
    "cloud",
    "development",
    "programmation",
    "langages de programmation",
    "apprentissage automatique",
    "analyse de données",
    "outils",
    "bibliothèques",
}

SOFT_SKILL_KEYWORDS = {
    "communication",
    "travail d'équipe",
    "travail en équipe",
    "esprit d'équipe",
    "teamwork",
    "leadership",
    "gestion de projet",
    "organisation",
    "adaptabilité",
    "autonomie",
    "rigueur",
    "esprit d'analyse",
    "résolution de problèmes",
    "problem solving",
    "agile",
    "scrum",
    "créativité",
    "écoute active",
    "pédagogie",
    "rédaction",
}

LANGUAGE_NAMES = {
    "arabic": "Arabe",
    "arabe": "Arabe",
    "français": "Français",
    "francais": "Français",
    "french": "Français",
    "anglais": "Anglais",
    "english": "Anglais",
    "espagnol": "Espagnol",
    "spanish": "Espagnol",
    "allemand": "Allemand",
    "german": "Allemand",
    "amazigh": "Amazigh",
    "italien": "Italien",
    "italian": "Italien",
}

KNOWN_CITIES = (
    "Casablanca", "Rabat", "Tanger", "Marrakech", "Fès", "Agadir", "Meknès", "Oujda",
    "Kénitra", "Tétouan", "Paris", "Lyon", "Télétravail", "Remote",
)


def extraire_texte(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return _pdf(path)
    if suffix in {".docx", ".doc"}:
        return _docx(path)
    raise ValueError("Formats acceptés : PDF et DOCX.")


def _pdf(path: Path) -> str:
    import pdfplumber

    chunks = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            chunks.append(page.extract_text() or "")
    return "\n".join(chunks)


def _docx(path: Path) -> str:
    from docx import Document

    doc = Document(str(path))
    return "\n".join(p.text for p in doc.paragraphs)


def _extraire_infos_personnelles(lignes: list[str], texte: str) -> dict[str, str]:
    email_m = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", texte)
    tel_m = re.search(r"(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{2,3}\)?[\s.-]?){3,5}\d{2,4}", texte)
    linkedin_m = re.search(r"https?://(?:www\.)?linkedin\.com/in/[A-Za-z0-9_-]+/?", texte, re.I)
    github_m = re.search(r"https?://(?:www\.)?github\.com/[A-Za-z0-9_-]+/?", texte, re.I)

    nom = ""
    for ln in lignes[:4]:
        if any(tok in ln.lower() for tok in ("@", "http", "formation", "compétence", "expérience", "profil")):
            continue
        if 2 <= len(ln.split()) <= 5 and len(ln) <= 60 and not any(ch.isdigit() for ch in ln):
            nom = ln
            break

    ville = ""
    low = texte.lower()
    for candidate in KNOWN_CITIES:
        if candidate.lower() in low:
            ville = candidate
            break

    return {
        "nom": nom,
        "email": email_m.group(0) if email_m else "",
        "telephone": tel_m.group(0).strip() if tel_m else "",
        "ville": ville,
        "linkedin": linkedin_m.group(0) if linkedin_m else "",
        "github": github_m.group(0) if github_m else "",
    }


def _decouper(lignes: list[str]) -> dict[str, str]:
    courant = "autres"
    buckets: dict[str, list[str]] = {
        "resume": [],
        "competences": [],
        "soft_skills": [],
        "experiences": [],
        "formation": [],
        "certifications": [],
        "projets": [],
        "langues": [],
        "autres": [],
    }
    for ln in lignes:
        if COMP_HEADERS.match(ln):
            courant = "competences"
            continue
        if SOFT_COMP_HEADERS.match(ln):
            courant = "soft_skills"
            continue
        if EXP_HEADERS.match(ln):
            courant = "experiences"
            continue
        if FORM_HEADERS.match(ln):
            courant = "formation"
            continue
        if CERT_HEADERS.match(ln):
            courant = "certifications"
            continue
        if PROJ_HEADERS.match(ln):
            courant = "projets"
            continue
        if LANG_HEADERS.match(ln):
            courant = "langues"
            continue
        if RESUME_HEADERS.match(ln):
            courant = "resume"
            continue
        if OTHER_HEADERS.match(ln):
            courant = "autres"
            continue
        buckets[courant].append(ln)
    return {key: "\n".join(value) for key, value in buckets.items()}


def _dedupe_skills(items: list[str]) -> list[str]:
    seen: set[str] = set()
    resultat: list[str] = []
    for item in items:
        key = normaliser_competence(item)
        if not key or key in seen:
            continue
        seen.add(key)
        resultat.append(item)
    normalized = {normaliser_competence(item) for item in resultat}
    if "scikit-learn" in normalized:
        resultat = [item for item in resultat if normaliser_competence(item) != "scikit"]
    return resultat[:80]


def _split_skill_lines(bloc: str) -> list[str]:
    if not bloc:
        return []
    items: list[str] = []
    for ligne in bloc.splitlines():
        if ":" in ligne:
            _, contenu = ligne.split(":", 1)
            ligne = contenu
        for raw in re.split(r"[,;•·|]", ligne):
            item = raw.strip(" -–\t")
            if not item or item.lower() in SKILL_CATEGORIES:
                continue
            if 2 <= len(item) <= 60:
                items.append(item)
    return items


def _competences(bloc_tech: str, bloc_soft: str, texte: str) -> tuple[list[str], list[str], list[str]]:
    raw_tech = _split_skill_lines(bloc_tech)
    raw_soft = _split_skill_lines(bloc_soft)

    # Compléter par l'extracteur du catalogue partagé (utile si le CV liste des mots séparés par des espaces).
    lang_keys = set(LANGUAGE_NAMES.keys()) | {v.lower() for v in LANGUAGE_NAMES.values()}
    for extracted in extraire_competences(texte):
        if extracted.lower() not in lang_keys:
            raw_tech.append(extracted)

    tech: list[str] = []
    soft: list[str] = list(raw_soft)
    for item in raw_tech:
        if item.lower() in SOFT_SKILL_KEYWORDS:
            soft.append(item)
        else:
            tech.append(item)

    tech = _dedupe_skills(tech)
    soft = _dedupe_skills(soft)
    all_skills = _dedupe_skills(tech + soft)
    return all_skills, tech, soft


def _puces(bloc: str) -> list[str]:
    if not bloc:
        return []
    resultat = []
    for ligne in bloc.splitlines():
        ligne = ligne.strip(" -•–\t")
        if len(ligne) > 5:
            resultat.append(ligne)
    return resultat[:25]


def _langues(bloc: str, autres: str) -> list[str]:
    resultat = []
    sources = [bloc]
    for ligne in autres.splitlines():
        if re.match(r"^\s*(languages|langues)\s*:", ligne, re.I):
            sources.append(ligne.split(":", 1)[1])

    for source in sources:
        if not source:
            continue
        for morceau in re.split(r"[,;•·|]", source):
            morceau = morceau.strip(" -–\t")
            if not morceau:
                continue
            match = re.match(r"^([A-Za-zÀ-ÿ]+)(.*)$", morceau)
            if not match:
                continue
            nom = match.group(1).lower()
            niveau = match.group(2).strip()
            langue = LANGUAGE_NAMES.get(nom)
            if not langue:
                continue
            valeur = f"{langue} {niveau}".strip()
            if valeur.lower() not in {item.lower() for item in resultat}:
                resultat.append(valeur)
    return resultat[:12]


def _structurer_heuristique(texte: str) -> dict:
    lignes = [re.sub(r"\s+", " ", ln).strip() for ln in texte.splitlines()]
    lignes = [ln for ln in lignes if ln]
    sections = _decouper(lignes)
    all_skills, tech_skills, soft_skills = _competences(
        sections.get("competences", ""),
        sections.get("soft_skills", ""),
        texte,
    )
    experiences = _puces(sections.get("experiences", ""))
    formations = _puces(sections.get("formation", ""))
    certifications = _puces(sections.get("certifications", ""))
    projets = _puces(sections.get("projets", ""))
    langues = _langues(sections.get("langues", ""), sections.get("autres", ""))
    infos = _extraire_infos_personnelles(lignes, texte)
    resume = sections.get("resume", "").replace("\n", " ").strip()[:600]

    return {
        "infos_personnelles": infos,
        "resume": resume,
        "competences": all_skills,
        "competences_techniques": tech_skills,
        "competences_comportementales": soft_skills,
        "experiences": experiences,
        "formation": formations,
        "formations": formations,
        "certifications": certifications,
        "langues": langues,
        "projets": projets,
        "cv_texte": texte.strip(),
        "parse_source": "heuristique",
    }


def structurer(texte: str, utiliser_llm: bool = True) -> dict:
    base = _structurer_heuristique(texte)
    if not utiliser_llm:
        return base

    try:
        from . import llm

        llm_data = llm.extraire_cv_json(texte)
    except Exception as exc:
        logger.warning("Échec parsing CV via LLM, repli heuristique : %s", exc)
        return base

    if not llm_data:
        return base

    infos = {
        k: (llm_data["infos_personnelles"].get(k) or base["infos_personnelles"].get(k) or "")
        for k in ("nom", "email", "telephone", "ville", "linkedin", "github")
    }
    tech = _dedupe_skills(llm_data["competences_techniques"] or base["competences_techniques"])
    soft = _dedupe_skills(llm_data["competences_comportementales"] or base["competences_comportementales"])
    all_skills = _dedupe_skills(tech + soft) or base["competences"]
    formations = llm_data["formations"] or base["formations"]

    return {
        "infos_personnelles": infos,
        "resume": llm_data["resume"] or base["resume"],
        "competences": all_skills,
        "competences_techniques": tech,
        "competences_comportementales": soft,
        "experiences": llm_data["experiences"] or base["experiences"],
        "formation": formations,
        "formations": formations,
        "certifications": llm_data["certifications"] or base["certifications"],
        "langues": llm_data["langues"] or base["langues"],
        "projets": llm_data["projets"] or base["projets"],
        "cv_texte": texte.strip(),
        "parse_source": "llm",
    }
