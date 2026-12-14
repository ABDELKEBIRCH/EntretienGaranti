"""Agent intelligent de suivi des réponses par e-mail (IMAP + classification)."""

from __future__ import annotations

import email
import imaplib
import logging
import re
from email.header import decode_header
from email.message import Message

from .. import db
from ..config import IMAP_FOLDER, IMAP_HOST, IMAP_PASSWORD, IMAP_PORT, IMAP_USE_SSL, IMAP_USER
from . import journal, llm

logger = logging.getLogger(__name__)


def imap_configure() -> bool:
    return bool(IMAP_HOST and IMAP_USER and IMAP_PASSWORD)


def _decode_mime(value: str | None) -> str:
    if not value:
        return ""
    parts = []
    for chunk, charset in decode_header(value):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return "".join(parts).strip()


def _extract_body(msg: Message) -> str:
    plain_parts: list[str] = []
    html_parts: list[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            disp = str(part.get("Content-Disposition") or "").lower()
            if "attachment" in disp:
                continue
            ctype = part.get_content_type()
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            charset = part.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if ctype == "text/plain":
                plain_parts.append(decoded)
            elif ctype == "text/html":
                html_parts.append(decoded)
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if msg.get_content_type() == "text/html":
                html_parts.append(decoded)
            else:
                plain_parts.append(decoded)

    if plain_parts:
        return "\n".join(plain_parts).strip()
    if html_parts:
        raw_html = "\n".join(html_parts)
        text = re.sub(r"(?is)<(script|style)\b[^>]*>.*?</\1\s*>", " ", raw_html)
        text = re.sub(r"(?s)<[^>]+>", " ", text)
        return re.sub(r"\s+", " ", text).strip()
    return ""


def lire_boite_imap(limit: int = 30) -> list[dict]:
    """Lit les messages récents depuis la boîte IMAP configurée."""
    if not imap_configure():
        return []
    messages: list[dict] = []
    client = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT) if IMAP_USE_SSL else imaplib.IMAP4(IMAP_HOST, IMAP_PORT)
    try:
        client.login(IMAP_USER, IMAP_PASSWORD)
        client.select(IMAP_FOLDER)
        status, data = client.search(None, "ALL")
        if status != "OK" or not data or not data[0]:
            return []
        ids = data[0].split()[-max(1, int(limit)):]
        for msg_id in reversed(ids):
            res, fetched = client.fetch(msg_id, "(RFC822)")
            if res != "OK" or not fetched or not isinstance(fetched[0], tuple):
                continue
            parsed = email.message_from_bytes(fetched[0][1])
            mid = _decode_mime(parsed.get("Message-ID")) or f"imap-{msg_id.decode(errors='ignore')}"
            messages.append(
                {
                    "message_id": mid,
                    "expediteur": _decode_mime(parsed.get("From")),
                    "destinataire": _decode_mime(parsed.get("To")),
                    "sujet": _decode_mime(parsed.get("Subject")),
                    "corps": _extract_body(parsed),
                    "date_reception": _decode_mime(parsed.get("Date")),
                }
            )
    finally:
        try:
            client.logout()
        except Exception:
            pass
    return messages


def _trouver_candidature(con, msg: dict, user_id: int | None = None) -> dict | None:
    texte = f"{msg.get('sujet') or ''}\n{msg.get('corps') or ''}"
    ref_match = re.search(r"EG-#(\d+)", texte, re.I)
    if ref_match:
        cid = int(ref_match.group(1))
        sql = """
            SELECT c.*, o.titre, o.entreprise, u.email AS user_email
            FROM candidatures c
            JOIN offres o ON o.id = c.offre_id
            JOIN users u ON u.id = c.user_id
            WHERE c.id = ?
        """
        params: tuple = (cid,)
        if user_id is not None:
            sql += " AND c.user_id = ?"
            params = (cid, user_id)
        row = db.fetchone(con, sql, params)
        if row:
            return row

    sql = """
        SELECT c.*, o.titre, o.entreprise, u.email AS user_email
        FROM candidatures c
        JOIN offres o ON o.id = c.offre_id
        JOIN users u ON u.id = c.user_id
        WHERE c.statut IN ('envoyee', 'reponse', 'a_envoyer')
    """
    params = ()
    if user_id is not None:
        sql += " AND c.user_id = ?"
        params = (user_id,)
    sql += " ORDER BY c.date_maj DESC"

    low_text = texte.lower()
    dest = (msg.get("destinataire") or "").lower()
    exp = (msg.get("expediteur") or "").lower()
    for cand in db.fetchall(con, sql, params):
        titre = (cand.get("titre") or "").strip().lower()
        entreprise = (cand.get("entreprise") or "").strip().lower()
        u_email = (cand.get("user_email") or "").strip().lower()
        titre_ok = bool(titre and len(titre) >= 4 and titre in low_text)
        ent_ok = bool(entreprise and len(entreprise) >= 3 and (entreprise in low_text or entreprise in exp))
        if (titre_ok and ent_ok) or (titre_ok and (not u_email or u_email in dest or u_email in low_text)):
            return cand
    return None


def traiter_messages(messages: list[dict], user_id: int | None = None) -> dict:
    """Analyse une liste de messages et met à jour les candidatures sans doublons."""
    stats = {
        "analyses": 0,
        "ignores_doublons": 0,
        "non_associes": 0,
        "mises_a_jour": 0,
        "details": [],
    }
    now = db.now_iso()
    events_to_log: list[tuple[int, str, dict]] = []

    with db.get_conn() as con:
        for msg in messages:
            mid = (msg.get("message_id") or "").strip()
            if not mid:
                continue
            if db.fetchone(con, "SELECT id FROM email_reponses WHERE message_id = ?", (mid,)):
                stats["ignores_doublons"] += 1
                continue

            cand = _trouver_candidature(con, msg, user_id=user_id)
            if not cand:
                stats["non_associes"] += 1
                continue

            sujet = (msg.get("sujet") or "")[:300]
            corps = (msg.get("corps") or "")[:4000]
            analyse = llm.classifier_reponse_email(
                sujet,
                corps,
                poste=cand.get("titre") or "",
                entreprise=cand.get("entreprise") or "",
            )
            classification = analyse["classification"]
            statut_avant = cand["statut"]
            statut_apres = statut_avant
            if classification == "acceptation":
                statut_apres = "entretien"
            elif classification == "refus":
                statut_apres = "refus"

            ent_date = cand.get("entretien_date") or analyse.get("entretien_date") or ""
            ent_lieu = cand.get("entretien_lieu") or analyse.get("entretien_lieu") or ""
            resume_retour = f"[{classification}] {analyse['raison']}"

            con.execute(
                """
                INSERT INTO email_reponses (
                    message_id, candidature_id, user_id, expediteur, destinataire,
                    sujet, corps_extrait, classification, raison,
                    statut_avant, statut_apres, date_reception, traite_le
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    cand["id"],
                    cand["user_id"],
                    (msg.get("expediteur") or "")[:200],
                    (msg.get("destinataire") or "")[:200],
                    sujet,
                    corps[:1200],
                    classification,
                    analyse["raison"],
                    statut_avant,
                    statut_apres,
                    (msg.get("date_reception") or "")[:80],
                    now,
                ),
            )

            con.execute(
                """
                UPDATE candidatures
                SET statut = ?, entretien_date = ?, entretien_lieu = ?,
                    dernier_retour_email = ?, date_maj = ?
                WHERE id = ?
                """,
                (statut_apres, ent_date, ent_lieu, resume_retour[:300], now, cand["id"]),
            )

            stats["analyses"] += 1
            if statut_apres != statut_avant:
                stats["mises_a_jour"] += 1

            events_to_log.append(
                (
                    cand["user_id"],
                    "reponse_email_detectee",
                    {
                        "candidature_id": cand["id"],
                        "classification": classification,
                        "statut_avant": statut_avant,
                        "statut_apres": statut_apres,
                    },
                )
            )
            if statut_apres == "entretien" and statut_avant != "entretien":
                events_to_log.append((cand["user_id"], "entretien_obtenu", {"id": cand["id"], "source": "agent_email"}))
                events_to_log.append((cand["user_id"], "agent_arrete", {"raison": "entretien obtenu via e-mail"}))

            stats["details"].append(
                {
                    "candidature_id": cand["id"],
                    "titre": cand.get("titre"),
                    "classification": classification,
                    "statut_avant": statut_avant,
                    "statut_apres": statut_apres,
                    "raison": analyse["raison"],
                }
            )

    for uid, action, details in events_to_log:
        journal.log(uid, action, details)
    return stats


def verifier_reponses_email(user_id: int | None = None, limit: int = 30) -> dict:
    """Point d'entrée complet : lit IMAP (si configuré) et traite les réponses."""
    if not imap_configure():
        return {
            "imap_configure": False,
            "analyses": 0,
            "ignores_doublons": 0,
            "non_associes": 0,
            "mises_a_jour": 0,
            "details": [],
            "message": "Boîte IMAP non configurée (IMAP_HOST / IMAP_USER / IMAP_PASSWORD).",
        }
    try:
        messages = lire_boite_imap(limit=limit)
        res = traiter_messages(messages, user_id=user_id)
        return {"imap_configure": True, **res}
    except Exception as exc:
        logger.exception("Erreur lors de la vérification IMAP : %s", exc)
        return {
            "imap_configure": True,
            "erreur": str(exc),
            "analyses": 0,
            "ignores_doublons": 0,
            "non_associes": 0,
            "mises_a_jour": 0,
            "details": [],
        }
