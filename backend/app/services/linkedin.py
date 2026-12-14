"""Connecteur LinkedIn Jobs (API officielle/partenaire si configurée + alternative légale)."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import httpx

from ..config import (
    ADZUNA_APP_ID,
    ADZUNA_APP_KEY,
    LINKEDIN_API_HOST,
    LINKEDIN_API_KEY,
    LINKEDIN_API_URL,
)
from . import collector

logger = logging.getLogger(__name__)

ARBEITNOW_API = "https://www.arbeitnow.com/api/job-board-api"


def _matches_criteres(item: dict, criteres: dict) -> bool:
    domaine = (criteres.get("domaine") or "").strip().lower()
    loc = (criteres.get("localisation") or "").strip().lower()
    contrat = (criteres.get("type_contrat") or "").strip().lower()
    comps = [str(c).strip().lower() for c in (criteres.get("competences") or []) if str(c).strip()]

    blob = " ".join(
        [
            str(item.get("titre") or ""),
            str(item.get("description") or ""),
            str(item.get("type_contrat") or ""),
        ]
    ).lower()
    ville = str(item.get("ville") or "").lower()

    if domaine:
        words = [w for w in domaine.split() if len(w) >= 3]
        if words and not any(w in blob for w in words):
            if not any(c in blob for c in comps):
                return False
    elif comps:
        if not any(c in blob for c in comps):
            return False

    if loc and loc not in ("télétravail", "remote"):
        if loc not in ville and "remote" not in ville and "télétravail" not in ville and loc not in blob:
            return False

    if contrat and contrat not in blob and contrat not in str(item.get("type_contrat") or "").lower():
        # Pour les offres distantes sans contrat explicite, ne filtrer que si un autre contrat explicite contredit.
        other_contracts = [c for c in ("cdi", "cdd", "stage", "alternance", "freelance") if c != contrat]
        if any(f" {oc} " in f" {blob} " for oc in other_contracts):
            return False

    return True


def _rechercher_api_officielle(criteres: dict, limit: int = 20) -> list[dict]:
    headers = {"Authorization": f"Bearer {LINKEDIN_API_KEY}"}
    if LINKEDIN_API_HOST:
        headers = {
            "X-RapidAPI-Key": LINKEDIN_API_KEY,
            "X-RapidAPI-Host": LINKEDIN_API_HOST,
        }
    keywords = " ".join(
        part
        for part in [
            (criteres.get("domaine") or "").strip(),
            " ".join((criteres.get("competences") or [])[:4]),
        ]
        if part
    ).strip() or "software"
    params = {
        "keywords": keywords,
        "location": (criteres.get("localisation") or "").strip(),
        "jobType": (criteres.get("type_contrat") or "").strip(),
        "limit": limit,
    }
    with httpx.Client(timeout=10.0, follow_redirects=True) as client:
        resp = client.get(LINKEDIN_API_URL, headers=headers, params=params)
        resp.raise_for_status()
        payload = resp.json()

    raw_items = (
        payload
        if isinstance(payload, list)
        else (payload.get("data") or payload.get("jobs") or payload.get("elements") or payload.get("results") or [])
    )
    normalized = []
    for job in raw_items[:limit]:
        if not isinstance(job, dict):
            continue
        normalized.append(
            {
                "source": "linkedin",
                "titre": str(job.get("title") or job.get("titre") or "Offre LinkedIn")[:180],
                "entreprise": str(job.get("company") or job.get("company_name") or job.get("entreprise") or "Entreprise LinkedIn")[:120],
                "ville": str(job.get("location") or job.get("ville") or criteres.get("localisation") or "Non précisé")[:160],
                "description": collector._strip_html(str(job.get("description") or ""))[:4000],
                "date_pub": str(job.get("postedAt") or job.get("date_pub") or datetime.now(timezone.utc).date().isoformat())[:40],
                "url": str(job.get("url") or job.get("applyUrl") or job.get("job_url") or ""),
                "type_contrat": str(job.get("employmentType") or job.get("type_contrat") or criteres.get("type_contrat") or ""),
            }
        )
    return normalized


def _rechercher_arbeitnow(criteres: dict, limit: int = 20) -> list[dict]:
    with httpx.Client(timeout=8.0, follow_redirects=True) as client:
        resp = client.get(
            ARBEITNOW_API,
            headers={"User-Agent": "EntretienGaranti/2.0 (job-search application)"},
        )
        resp.raise_for_status()
        jobs = resp.json().get("data", [])

    items = []
    for job in jobs:
        job_types = ", ".join(job.get("job_types") or [])
        cand = {
            "source": "arbeitnow",
            "titre": str(job.get("title") or "Offre")[:180],
            "entreprise": str(job.get("company_name") or "")[:120],
            "ville": str(job.get("location") or ("Télétravail" if job.get("remote") else ""))[:160],
            "description": collector._strip_html(str(job.get("description") or ""))[:4000],
            "date_pub": str(job.get("created_at") or datetime.now(timezone.utc).date().isoformat())[:40],
            "url": str(job.get("url") or ""),
            "type_contrat": job_types,
            "competences_requises": [str(t) for t in (job.get("tags") or []) if t],
        }
        if _matches_criteres(cand, criteres):
            items.append(cand)
        if len(items) >= limit:
            break
    return items


def _rechercher_adzuna(criteres: dict, limit: int = 20) -> list[dict]:
    what = " ".join(
        p for p in [(criteres.get("domaine") or "").strip(), *(criteres.get("competences") or [])[:3]] if p
    ).strip() or "developer"
    where = (criteres.get("localisation") or "").strip()
    url = "https://api.adzuna.com/v1/api/jobs/fr/search/1"
    with httpx.Client(timeout=8.0, follow_redirects=True) as client:
        resp = client.get(
            url,
            params={
                "app_id": ADZUNA_APP_ID,
                "app_key": ADZUNA_APP_KEY,
                "what": what,
                "where": where,
                "results_per_page": min(limit, 25),
            },
        )
        resp.raise_for_status()
        results = resp.json().get("results", [])

    items = []
    for job in results[:limit]:
        items.append(
            {
                "source": "linkedin",
                "titre": str(job.get("title") or "Offre")[:180],
                "entreprise": str((job.get("company") or {}).get("display_name") or "")[:120],
                "ville": str((job.get("location") or {}).get("display_name") or where)[:160],
                "description": collector._strip_html(str(job.get("description") or ""))[:4000],
                "date_pub": str(job.get("created") or "")[:40],
                "url": str(job.get("redirect_url") or ""),
                "type_contrat": str(job.get("contract_type") or criteres.get("type_contrat") or ""),
            }
        )
    return items


def rechercher_offres_linkedin(criteres: dict, limit: int = 20) -> dict:
    """
    Récupère des offres LinkedIn via API officielle/partenaire si configurée,
    sinon bascule proprement vers une alternative publique conforme aux CGU.
    """
    mode = "alternative_publique"
    note = (
        "L'API officielle LinkedIn Jobs nécessite un partenariat Talent Solutions. "
        "Repli conforme activé vers des sources publiques autorisées (Remotive / Arbeitnow) + import manuel."
    )
    items: list[dict] = []

    if LINKEDIN_API_URL and LINKEDIN_API_KEY:
        try:
            items = _rechercher_api_officielle(criteres, limit=limit)
            mode = "api_officielle"
            note = "Offres récupérées via le connecteur API LinkedIn configuré."
        except Exception as exc:
            logger.warning("Échec API LinkedIn configurée (%s), bascule alternative.", exc)

    if not items and ADZUNA_APP_ID and ADZUNA_APP_KEY:
        try:
            items = _rechercher_adzuna(criteres, limit=limit)
            mode = "api_partenaire_adzuna"
            note = "Offres récupérées via l'API partenaire Adzuna configurée."
        except Exception as exc:
            logger.warning("Échec API Adzuna (%s), bascule alternative.", exc)

    if not items:
        try:
            items = _rechercher_arbeitnow(criteres, limit=limit)
        except Exception as exc:
            logger.warning("Source publique Arbeitnow indisponible : %s", exc)
        try:
            collector.charger_remotive(limit=50)
        except Exception:
            pass

    ajoutees = 0
    for item in items:
        if collector._upsert(item):
            ajoutees += 1

    if not items:
        # Dernier repli hors-ligne : s'assurer que le jeu de démo est chargé et filtré.
        collector.charger_demo()
        existing = [o for o in collector.lister(["demo", "remotive", "rss", "linkedin", "arbeitnow"]) if _matches_criteres(o, criteres)]
        if mode == "alternative_publique":
            mode = "repli_local"
            note = (
                "Sources distantes injoignables ou aucune API LinkedIn configurée : "
                "filtrage appliqué sur les offres locales déjà collectées."
            )
        return {
            "mode": mode,
            "note": note,
            "ajoutees": ajoutees,
            "total_trouvees": len(existing),
            "offres": existing[:limit],
        }

    return {
        "mode": mode,
        "note": note,
        "ajoutees": ajoutees,
        "total_trouvees": len(items),
        "offres": items,
    }
