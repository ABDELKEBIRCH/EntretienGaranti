from __future__ import annotations

import io
import json
from types import SimpleNamespace

from docx import Document
from fastapi import UploadFile

from app import config, db
from app.routers import auth_routes, candidatures, dashboard, offres, profil
from app.services import collector, documents, email, linkedin, llm, mail_agent


def _setup_isolated_db(tmp_path):
    test_db = tmp_path / "features.db"
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    db.DB_PATH = test_db
    config.DB_PATH = test_db
    config.UPLOAD_DIR = upload_dir
    db.UPLOAD_DIR = upload_dir
    db.init_db(test_db)
    collector.charger_demo()
    return test_db


def _create_verified_user(nom="Sara Test", mail="sara.features@example.com", formule="garanti"):
    links = []
    orig = auth_routes.envoyer_verification_email
    auth_routes.envoyer_verification_email = lambda dest, n, link: links.append(link) or True
    try:
        auth_routes.register(
            auth_routes.RegisterIn(
                nom=nom,
                email=mail,
                password="motdepasse",
                password_confirm="motdepasse",
                consentement_09_08=True,
                formule=formule,
            )
        )
        from urllib.parse import parse_qs, urlparse

        tok = parse_qs(urlparse(links[-1]).query)["token"][0]
        auth_routes.verifier_email(tok)
        login = auth_routes.login(auth_routes.LoginIn(email=mail, password="motdepasse"))
        return login["user"]
    finally:
        auth_routes.envoyer_verification_email = orig


def test_notification_email_envoi_succes_et_echec(tmp_path):
    _setup_isolated_db(tmp_path)
    user = _create_verified_user()
    profil.put_profil(
        profil.ProfilIn(
            competences=["Python", "FastAPI", "SQL"],
            experiences=["Stage Python Atlas"],
            formation=["Licence informatique"],
            pref_poste="développeur python",
            pref_ville="Casablanca",
        ),
        user,
    )
    rec = offres.recommandees(user)
    oid = rec["offres"][0]["id"]
    cand = candidatures.creer(candidatures.CreateIn(offre_id=oid), user)
    cid = cand["id"]
    candidatures.generer_lettre(cid, user)

    orig_host, orig_from, orig_send = email.SMTP_HOST, email.SMTP_FROM, email._send_smtp
    try:
        # 1. Succès SMTP simulé
        email.SMTP_HOST = "smtp.exemple.local"
        email.SMTP_FROM = "candidat@exemple.local"
        sent_messages = []
        email._send_smtp = lambda msg: sent_messages.append(msg)

        res_ok = candidatures.envoyer(
            cid,
            candidatures.EnvoyerIn(email_entreprise="rh@atlas-labs.ma"),
            user,
        )
        assert res_ok["email_envoi_statut"] == "envoye"
        assert len(sent_messages) == 1
        assert f"[EG-#{cid}]" in sent_messages[0]["Subject"]

        with db.get_conn() as con:
            row = db.fetchone(con, "SELECT * FROM candidatures WHERE id = ?", (cid,))
        assert row["statut"] == "envoyee"
        assert row["email_envoi_statut"] == "envoye"

        # 2. Échec SMTP simulé sur une 2e candidature
        oid2 = rec["offres"][1]["id"]
        cand2 = candidatures.creer(candidatures.CreateIn(offre_id=oid2), user)
        cid2 = cand2["id"]
        candidatures.generer_lettre(cid2, user)

        def _boom(_msg):
            raise RuntimeError("Connexion SMTP refusée")

        email._send_smtp = _boom
        res_err = candidatures.envoyer(
            cid2,
            candidatures.EnvoyerIn(email_entreprise="rh@autre.ma"),
            user,
        )
        assert res_err["email_envoi_statut"] == "echoue"
        assert "Connexion SMTP refusée" in res_err["email_envoi_erreur"]

        with db.get_conn() as con:
            row2 = db.fetchone(con, "SELECT * FROM candidatures WHERE id = ?", (cid2,))
        assert row2["email_envoi_statut"] == "echoue"
    finally:
        email.SMTP_HOST, email.SMTP_FROM, email._send_smtp = orig_host, orig_from, orig_send


def test_agent_suivi_reponses_email_classification_et_deduplication(tmp_path):
    _setup_isolated_db(tmp_path)
    user = _create_verified_user(mail="agent.user@example.com")
    profil.put_profil(
        profil.ProfilIn(competences=["Python", "SQL"], pref_poste="data", pref_ville="Agadir"),
        user,
    )
    rec = offres.recommandees(user)
    c1 = candidatures.creer(candidatures.CreateIn(offre_id=rec["offres"][0]["id"]), user)["id"]
    c2 = candidatures.creer(candidatures.CreateIn(offre_id=rec["offres"][1]["id"]), user)["id"]
    c3 = candidatures.creer(candidatures.CreateIn(offre_id=rec["offres"][2]["id"]), user)["id"]

    with db.get_conn() as con:
        con.execute("UPDATE candidatures SET statut = 'envoyee' WHERE id IN (?, ?, ?)", (c1, c2, c3))

    # 1. Réponse ambiguë / en attente -> statut conservé
    res_wait = candidatures.verifier_reponses(
        candidatures.VerifierReponsesIn(
            messages=[
                {
                    "message_id": "<msg-wait-1@exemple.ma>",
                    "expediteur": "rh@entreprise.ma",
                    "destinataire": user["email"],
                    "sujet": f"Re: [EG-#{c1}] Accusé de réception",
                    "corps": "Nous avons bien reçu votre dossier, il est en cours d'étude.",
                }
            ]
        ),
        user,
    )
    assert res_wait["analyses"] == 1
    assert res_wait["mises_a_jour"] == 0

    # 2. Doublon exact du même message_id -> ignoré
    res_dup = candidatures.verifier_reponses(
        candidatures.VerifierReponsesIn(
            messages=[
                {
                    "message_id": "<msg-wait-1@exemple.ma>",
                    "expediteur": "rh@entreprise.ma",
                    "destinataire": user["email"],
                    "sujet": f"Re: [EG-#{c1}] Accusé de réception",
                    "corps": "Nous avons bien reçu votre dossier, il est en cours d'étude.",
                }
            ]
        ),
        user,
    )
    assert res_dup["ignores_doublons"] == 1
    assert res_dup["analyses"] == 0

    # 3. Refus + Invitation entretien (acceptation)
    res_dec = candidatures.verifier_reponses(
        candidatures.VerifierReponsesIn(
            messages=[
                {
                    "message_id": "<msg-refus-2@exemple.ma>",
                    "expediteur": "recrutement@boite.ma",
                    "destinataire": user["email"],
                    "sujet": f"Re: [EG-#{c2}] Votre candidature",
                    "corps": "Nous ne pouvons pas retenir votre candidature pour ce poste.",
                },
                {
                    "message_id": "<msg-accept-3@exemple.ma>",
                    "expediteur": "talent@datahub.ma",
                    "destinataire": user["email"],
                    "sujet": f"Re: [EG-#{c3}] Invitation à un entretien",
                    "corps": "Bonjour, nous souhaitons vous proposer un entretien le 2026-12-20 10:30 en visioconférence https://meet.example.com/abc",
                },
            ]
        ),
        user,
    )
    assert res_dec["analyses"] == 2
    assert res_dec["mises_a_jour"] == 2

    with db.get_conn() as con:
        r1 = db.fetchone(con, "SELECT statut FROM candidatures WHERE id = ?", (c1,))
        r2 = db.fetchone(con, "SELECT statut FROM candidatures WHERE id = ?", (c2,))
        r3 = db.fetchone(con, "SELECT statut, entretien_date, entretien_lieu FROM candidatures WHERE id = ?", (c3,))
    assert r1["statut"] == "envoyee"
    assert r2["statut"] == "refus"
    assert r3["statut"] == "entretien"
    assert "2026-12-20" in r3["entretien_date"]
    assert "meet.example.com" in r3["entretien_lieu"]
    assert dashboard.dashboard(user)["agent_arrete"] is True
    assert len(candidatures.reponses_email(c3, user)["items"]) == 1


def test_linkedin_api_et_repli_sans_doublons(tmp_path):
    _setup_isolated_db(tmp_path)
    user = _create_verified_user(mail="li.user@example.com")

    orig_url, orig_key = linkedin.LINKEDIN_API_URL, linkedin.LINKEDIN_API_KEY
    orig_off = linkedin._rechercher_api_officielle
    try:
        linkedin.LINKEDIN_API_URL = "https://api.linkedin.test/jobs"
        linkedin.LINKEDIN_API_KEY = "fake-token"
        linkedin._rechercher_api_officielle = lambda criteres, limit=20: [
            {
                "source": "linkedin",
                "titre": "Python Backend Developer",
                "entreprise": "Tech Maghreb",
                "ville": "Casablanca",
                "description": "FastAPI, PostgreSQL, Docker, CDI.",
                "date_pub": "2026-12-10",
                "url": "https://www.linkedin.com/jobs/view/123456",
                "type_contrat": "CDI",
            }
        ]
        res1 = offres.collecter_linkedin(
            offres.LinkedInSearchIn(domaine="Python", localisation="Casablanca", type_contrat="CDI"),
            user,
        )
        assert res1["mode"] == "api_officielle"
        assert res1["ajoutees"] == 1

        # Second appel identique : aucune duplication en base
        res2 = offres.collecter_linkedin(
            offres.LinkedInSearchIn(domaine="Python", localisation="Casablanca", type_contrat="CDI"),
            user,
        )
        assert res2["ajoutees"] == 0
    finally:
        linkedin.LINKEDIN_API_URL, linkedin.LINKEDIN_API_KEY = orig_url, orig_key
        linkedin._rechercher_api_officielle = orig_off


def test_analyse_cv_previsualisation_avant_sauvegarde_et_template_pdf(tmp_path):
    _setup_isolated_db(tmp_path)
    user = _create_verified_user(mail="cv.user@example.com")

    # Créer un DOCX en mémoire
    doc = Document()
    for line in [
        "Abdellah Test",
        "abdellah@example.com | Casablanca",
        "RÉSUMÉ",
        "Développeur Python et Data Engineer.",
        "COMPÉTENCES",
        "Python, FastAPI, SQL, Docker",
        "COMPÉTENCES COMPORTEMENTALES",
        "Communication, Esprit d'équipe",
        "EXPÉRIENCES",
        "Stage Data Engineer chez Atlas Data Labs",
        "FORMATION",
        "Master Data Science 2026",
        "PROJETS",
        "Entretien Garanti AI Agent",
        "CERTIFICATIONS",
        "PCAP Python",
        "LANGUES",
        "Français, Anglais",
    ]:
        doc.add_paragraph(line)
    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)

    upload = UploadFile(filename="mon_cv.docx", file=buf)
    analysed = profil.analyser_cv(upload, user)
    assert analysed["cv_filename"] == "mon_cv.docx"
    assert "Python" in analysed["extraction"]["competences"]
    assert "Entretien Garanti AI Agent" in analysed["extraction"]["projets"]

    # Vérifier que /api/auth/me retourne bien tous les champs JSON parsés (dict / list)
    me = auth_routes.me(user)
    assert isinstance(me["profil"]["infos_personnelles"], dict)
    assert isinstance(me["profil"]["competences_comportementales"], list)
    assert isinstance(me["profil"]["certifications"], list)
    assert isinstance(me["profil"]["projets"], list)

    # Vérifier que le profil en BDD n'est PAS encore écrasé avant validation manuelle
    avant = profil.get_profil(user)
    assert avant.get("cv_filename", "") == ""

    # Enregistrement après vérification utilisateur
    ext = analysed["extraction"]
    saved = profil.put_profil(
        profil.ProfilIn(
            infos_personnelles=ext["infos_personnelles"],
            resume=ext["resume"],
            competences=ext["competences"],
            competences_comportementales=ext["competences_comportementales"],
            experiences=ext["experiences"],
            formation=ext["formations"],
            certifications=ext["certifications"],
            langues=ext["langues"],
            projets=ext["projets"],
            pref_poste="Python Developer",
            pref_ville="Casablanca",
            cv_texte=ext["cv_texte"],
            cv_filename=analysed["cv_filename"],
        ),
        user,
    )
    assert saved["resume"] == "Développeur Python et Data Engineer."
    assert "PCAP Python" in saved["certifications"]

    # Prévisualisation HTML + Téléchargement PDF depuis le profil
    prev_resp = profil.previsualiser_cv_profil(offre_id=None, user=user)
    prev_html = prev_resp.body.decode("utf-8")
    assert "Entretien Garanti AI Agent" in prev_html
    assert "PCAP Python" in prev_html

    pdf_resp = profil.telecharger_cv_profil_pdf(offre_id=None, user=user)
    assert pdf_resp.media_type == "application/pdf"
    assert pdf_resp.body.startswith(b"%PDF")

    # Prévisualisation + PDF ciblés pour une candidature spécifique
    rec = offres.recommandees(user)
    cid = candidatures.creer(candidatures.CreateIn(offre_id=rec["offres"][0]["id"]), user)["id"]
    cand_prev = candidatures.previsualiser_cv_adapte(cid, user)
    assert "Ciblé pour" in cand_prev.body.decode("utf-8")
    cand_pdf = candidatures.telecharger_cv_adapte_pdf(cid, user)
    assert cand_pdf.media_type == "application/pdf"
    assert cand_pdf.body.startswith(b"%PDF")
