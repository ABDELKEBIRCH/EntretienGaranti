"""Service d'envoi d'e-mails SMTP (vérification, candidatures et entretiens)."""

from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage

from ..config import (
    SMTP_FROM,
    SMTP_HOST,
    SMTP_PASSWORD,
    SMTP_PORT,
    SMTP_STARTTLS,
    SMTP_USER,
)

logger = logging.getLogger(__name__)


def smtp_configure() -> bool:
    return bool(SMTP_HOST and SMTP_FROM)


def _send_smtp(message: EmailMessage) -> None:
    with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15) as server:
        if SMTP_STARTTLS:
            server.starttls()
        if SMTP_USER:
            server.login(SMTP_USER, SMTP_PASSWORD)
        server.send_message(message)


def envoyer_confirmation_entretien(
    destinataire: str,
    nom: str,
    poste: str,
    entreprise: str,
    date: str = "",
    lieu: str = "",
    notes: str = "",
) -> bool:
    if not smtp_configure() or not destinataire:
        return False
    message = EmailMessage()
    message["Subject"] = f"Entretien confirmé — {poste}"
    message["From"] = SMTP_FROM
    message["To"] = destinataire
    details = [
        f"Bonjour {nom},",
        "",
        f"Votre entretien pour le poste « {poste} » chez {entreprise or 'l’entreprise'} est confirmé.",
    ]
    if date:
        details.append(f"Date et heure : {date}")
    if lieu:
        details.append(f"Lieu ou lien : {lieu}")
    if notes:
        details.extend(["", f"Informations complémentaires : {notes}"])
    details.extend(["", "Bonne préparation,", "L’équipe Entretien garanti"])
    message.set_content("\n".join(details))
    _send_smtp(message)
    return True


def envoyer_verification_email(destinataire: str, nom: str, lien: str) -> bool:
    if not smtp_configure() or not destinataire:
        logger.info("SMTP non configuré ; lien de vérification non envoyé pour %s", destinataire)
        return False

    message = EmailMessage()
    message["Subject"] = "Vérifiez votre adresse e-mail — Entretien garanti"
    message["From"] = SMTP_FROM
    message["To"] = destinataire

    message.set_content(
        f"""Bonjour {nom},

Merci pour votre inscription sur Entretien garanti.

Pour vérifier votre adresse e-mail, cliquez sur ce lien :

{lien}

Ce lien expire dans 24 heures.

L'équipe Entretien garanti
"""
    )

    _send_smtp(message)
    return True


def envoyer_candidature_email(
    destinataire: str,
    candidature_id: int,
    candidat_nom: str,
    candidat_email: str,
    poste: str,
    entreprise: str,
    lettre: str,
    competences: list[str] | None = None,
    resume: str = "",
    cv_pdf_bytes: bytes | None = None,
) -> dict[str, str]:
    """Envoie la candidature par SMTP à l'adresse de l'entreprise simulée."""
    cible = (destinataire or "").strip()
    if not smtp_configure() or not cible:
        reason = "Configuration SMTP ou adresse entreprise manquante."
        logger.info("Envoi e-mail candidature #%s ignoré : %s", candidature_id, reason)
        return {"statut": "non_configure", "destinataire": cible, "erreur": reason}

    message = EmailMessage()
    message["Subject"] = f"[EG-#{candidature_id}] Candidature — {poste} ({candidat_nom})"
    message["From"] = SMTP_FROM
    message["To"] = cible
    if candidat_email:
        message["Reply-To"] = candidat_email

    comps_txt = ", ".join((competences or [])[:12]) or "Voir profil joint"
    sections = [
        f"Nouvelle candidature transmise via Entretien garanti (référence EG-#{candidature_id})",
        "",
        f"Poste : {poste}",
        f"Entreprise : {entreprise or 'Entreprise'}",
        f"Candidat(e) : {candidat_nom}",
        f"E-mail du candidat : {candidat_email}",
        f"Compétences clés : {comps_txt}",
    ]
    if resume:
        sections.extend(["", f"Résumé du profil : {resume}"])
    sections.extend(["", "--- Lettre de motivation ---", "", lettre.strip()])
    message.set_content("\n".join(sections))

    if cv_pdf_bytes:
        message.add_attachment(
            cv_pdf_bytes,
            maintype="application",
            subtype="pdf",
            filename=f"CV-{candidature_id}.pdf",
        )

    try:
        _send_smtp(message)
        logger.info("E-mail candidature #%s envoyé vers %s", candidature_id, cible)
        return {"statut": "envoye", "destinataire": cible, "erreur": ""}
    except Exception as exc:
        logger.warning("Échec envoi e-mail candidature #%s vers %s : %s", candidature_id, cible, exc)
        return {"statut": "echoue", "destinataire": cible, "erreur": str(exc)[:300]}
