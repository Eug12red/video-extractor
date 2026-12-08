"""Traitement de ce que renvoie le modèle : lire sa réponse, en faire le résultat d'un plan, et l'enregistrer.

Utilisé par import_video.py (qui, lui, ne fait que parler au modèle).
Résultat : descriptions.json dans chaque dossier de plans, réécrit en entier après chaque plan
(le fichier reste toujours un JSON complet, et un arrêt ne perd que le plan en cours).
"""
import json
import re
from datetime import datetime
from pathlib import Path


def lire_json(texte: str) -> dict | None:
    """La réponse du modèle -> dict. Tolère un bloc ```json … ``` ou du texte autour."""
    trouve = re.search(r"\{.*\}", texte, re.DOTALL)
    if not trouve:
        return None
    try:
        return json.loads(trouve.group(0))
    except json.JSONDecodeError:
        return None


# ───────────────────────── le résultat d'un plan ─────────────────────────

def resultat_plan(plan: dict, reponse: str, usage: dict, duree_s: float) -> dict:
    """Un plan décrit -> son résultat : les infos du plan, l'analyse, et la réponse brute si elle est illisible."""
    analyse = lire_json(reponse)
    return {**plan, "analyse": analyse,
            "erreur": None if analyse else {"type": "reponse_illisible", "message": "la réponse n'est pas du JSON"},
            "reponse_brute": None if analyse else reponse,
            "jetons": usage.get("prompt_tokens"),
            "duree_analyse_s": round(duree_s, 1)}


def resultat_refus(plan: dict, message: str, details: dict) -> dict:
    """Un plan refusé par le serveur (trop long pour son contexte…) -> son résultat, avec la raison du refus."""
    return {**plan, "analyse": None, "erreur": {
        "type": details.get("type", "refus"),
        "message": message,
        "jetons_demandes": details.get("n_prompt_tokens"),
        "contexte_max": details.get("n_ctx"),
    }}


# ───────────────────────── descriptions.json ─────────────────────────

def lire_descriptions(sortie: Path) -> dict:
    """Les plans déjà décrits d'un descriptions.json existant : {fichier du plan: résultat} (vide s'il n'existe pas)."""
    if not sortie.exists():
        return {}
    return {p["fichier"]: p for p in json.loads(sortie.read_text(encoding="utf-8"))["plans"]}


def ecrire_descriptions(sortie: Path, video: str, modele: str, prompt: str, resultats: list[dict]) -> None:
    """Réécrit descriptions.json avec tous les plans décrits jusqu'ici."""
    sortie.write_text(json.dumps({
        "video": video,
        "modele": modele,
        "prompt": prompt,
        "envoi": "vidéo du plan, telle quelle",
        "decrit_le": datetime.now().isoformat(timespec="seconds"),
        "plans": resultats,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
