from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

from .. import db
from ..auth import current_user
from ..config import UPLOAD_DIR
from ..services import documents, journal
from ..services.parser import extraire_texte, structurer

router = APIRouter(prefix="/api/profil", tags=["profil"])


class ProfilIn(BaseModel):
    infos_personnelles: dict[str, str] | None = None
    resume: str | None = None
    competences: list[str] | None = None
    competences_comportementales: list[str] | None = None
    experiences: list[str] | None = None
    formation: list[str] | None = None
    certifications: list[str] | None = None
    langues: list[str] | None = None
    projets: list[str] | None = None
    pref_poste: str | None = None
    pref_ville: str | None = None
    pref_contrat: str | None = None
    cv_texte: str | None = None
    cv_filename: str | None = None


def _dump_profil(row: dict) -> dict:
    out = dict(row)
    out["infos_personnelles"] = db.parse_json(out.get("infos_personnelles"), {})
    for key in (
        "competences",
        "competences_comportementales",
        "experiences",
        "formation",
        "certifications",
        "langues",
        "projets",
    ):
        out[key] = db.parse_json(out.get(key), [])
    return out


@router.get("")
def get_profil(user: dict = Depends(current_user)):
    with db.get_conn() as con:
        row = db.fetchone(con, "SELECT * FROM profils WHERE user_id = ?", (user["id"],))
    return _dump_profil(row) if row else {}


@router.put("")
def put_profil(body: ProfilIn, user: dict = Depends(current_user)):
    with db.get_conn() as con:
        row = db.fetchone(con, "SELECT * FROM profils WHERE user_id = ?", (user["id"],))
        if not row:
            con.execute("INSERT INTO profils (user_id) VALUES (?)", (user["id"],))
            row = db.fetchone(con, "SELECT * FROM profils WHERE user_id = ?", (user["id"],))

        data = _dump_profil(row)
        updates = body.model_dump(exclude_none=True)
        for key, value in updates.items():
            data[key] = value

        con.execute(
            """
            UPDATE profils SET
                infos_personnelles=?,
                resume=?,
                competences=?,
                competences_comportementales=?,
                experiences=?,
                formation=?,
                certifications=?,
                langues=?,
                projets=?,
                pref_poste=?,
                pref_ville=?,
                pref_contrat=?,
                cv_texte=?,
                cv_filename=?
            WHERE user_id=?
            """,
            (
                json.dumps(data.get("infos_personnelles") or {}, ensure_ascii=False),
                data.get("resume") or "",
                json.dumps(data.get("competences") or [], ensure_ascii=False),
                json.dumps(data.get("competences_comportementales") or [], ensure_ascii=False),
                json.dumps(data.get("experiences") or [], ensure_ascii=False),
                json.dumps(data.get("formation") or [], ensure_ascii=False),
                json.dumps(data.get("certifications") or [], ensure_ascii=False),
                json.dumps(data.get("langues") or [], ensure_ascii=False),
                json.dumps(data.get("projets") or [], ensure_ascii=False),
                data.get("pref_poste") or "",
                data.get("pref_ville") or "",
                data.get("pref_contrat") or "",
                data.get("cv_texte") or "",
                data.get("cv_filename") or "",
                user["id"],
            ),
        )
        row = db.fetchone(con, "SELECT * FROM profils WHERE user_id = ?", (user["id"],))

    journal.log(user["id"], "maj_profil", {})
    return _dump_profil(row)


def _read_and_parse_cv(file: UploadFile, user: dict) -> tuple[str, dict]:
    name = file.filename or "cv.pdf"
    suffix = Path(name).suffix.lower()
    if suffix not in {".pdf", ".docx"}:
        raise HTTPException(status_code=400, detail="CV au format PDF ou DOCX uniquement.")

    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    dest = UPLOAD_DIR / f"user_{user['id']}{suffix}"
    content = file.file.read()
    if len(content) > 8_000_000:
        raise HTTPException(status_code=400, detail="Fichier trop volumineux (8 Mo max).")
    dest.write_bytes(content)

    try:
        texte = extraire_texte(dest)
        struct = structurer(texte, utiliser_llm=True)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Lecture du CV impossible : {exc}") from exc
    return name, struct


@router.post("/cv/analyser")
def analyser_cv(
    file: UploadFile = File(...),
    user: dict = Depends(current_user),
):
    """Analyse un CV PDF/DOCX et retourne le JSON structuré pour vérification avant sauvegarde."""
    name, struct = _read_and_parse_cv(file, user)
    journal.log(
        user["id"],
        "analyse_cv",
        {"fichier": name, "source": struct.get("parse_source", "heuristique")},
    )
    return {
        "cv_filename": name,
        "parse_source": struct.get("parse_source", "heuristique"),
        "extraction": struct,
    }


@router.post("/cv")
def upload_cv(
    file: UploadFile = File(...),
    user: dict = Depends(current_user),
):
    name, struct = _read_and_parse_cv(file, user)
    with db.get_conn() as con:
        con.execute(
            """
            INSERT INTO profils (user_id)
            VALUES (?)
            ON CONFLICT(user_id) DO NOTHING
            """,
            (user["id"],),
        )
        con.execute(
            """
            UPDATE profils SET
                infos_personnelles=?,
                resume=?,
                competences=?,
                competences_comportementales=?,
                experiences=?,
                formation=?,
                certifications=?,
                langues=?,
                projets=?,
                cv_texte=?,
                cv_filename=?
            WHERE user_id=?
            """,
            (
                json.dumps(struct.get("infos_personnelles") or {}, ensure_ascii=False),
                struct.get("resume") or "",
                json.dumps(struct.get("competences") or [], ensure_ascii=False),
                json.dumps(struct.get("competences_comportementales") or [], ensure_ascii=False),
                json.dumps(struct.get("experiences") or [], ensure_ascii=False),
                json.dumps(struct.get("formation") or [], ensure_ascii=False),
                json.dumps(struct.get("certifications") or [], ensure_ascii=False),
                json.dumps(struct.get("langues") or [], ensure_ascii=False),
                json.dumps(struct.get("projets") or [], ensure_ascii=False),
                struct.get("cv_texte") or "",
                name,
                user["id"],
            ),
        )
        row = db.fetchone(con, "SELECT * FROM profils WHERE user_id = ?", (user["id"],))

    journal.log(
        user["id"],
        "import_cv",
        {"fichier": name, "competences": len(struct.get("competences") or []), "source": struct.get("parse_source")},
    )
    out = _dump_profil(row)
    out["parse_source"] = struct.get("parse_source", "heuristique")
    return out


def _cv_context(user: dict, offre_id: int | None):
    with db.get_conn() as con:
        row = db.fetchone(con, "SELECT * FROM profils WHERE user_id = ?", (user["id"],))
        offre = db.fetchone(con, "SELECT * FROM offres WHERE id = ?", (offre_id,)) if offre_id else None
    if not row:
        raise HTTPException(status_code=400, detail="Complétez votre profil avant de générer un CV.")
    profil = _dump_profil(row)
    profil["nom"] = user["nom"]
    return profil, offre


@router.get("/cv/preview")
def previsualiser_cv_profil(
    offre_id: int | None = Query(default=None),
    user: dict = Depends(current_user),
):
    """Prévisualisation HTML structurée du CV généré depuis le profil (optionnellement adapté à une offre)."""
    profil, offre = _cv_context(user, offre_id)
    html_doc = documents.creer_cv_preview_html(profil, offre, user.get("email", ""))
    return HTMLResponse(content=html_doc)


@router.get("/cv/pdf")
def telecharger_cv_profil_pdf(
    offre_id: int | None = Query(default=None),
    user: dict = Depends(current_user),
):
    """Téléchargement du CV généré au format PDF depuis un template professionnel."""
    profil, offre = _cv_context(user, offre_id)
    pdf_bytes = documents.creer_cv_pdf(profil, offre, user.get("email", ""))
    journal.log(user["id"], "cv_template_pdf_telecharge", {"offre_id": offre_id})
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="CV-Entretien-Garanti.pdf"'},
    )
