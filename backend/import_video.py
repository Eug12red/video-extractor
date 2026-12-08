"""Envoyer les plans découpés (dossier out/) au modèle de vision, et enregistrer sa description de chaque plan.

Chaque plan est envoyé tel quel, en vidéo (le serveur llama.cpp la lit lui-même), avec le prompt de prompt_video.md.

Utilisation :
    python import_video.py                              (tous les dossiers *_plans de out/)
    python import_video.py video_plans                  (un seul dossier de out/)
    python import_video.py --url http://127.0.0.1:8081  (un autre serveur de modèle)

Résultat : descriptions.json dans chaque dossier de plans (écrit par export_analyse.py). Un plan déjà décrit
est sauté (sauf --ecraser), on peut donc arrêter et relancer. Un plan que le modèle refuse (trop long pour
son contexte…) est noté avec son erreur, et les autres plans continuent.
"""
import argparse
import base64
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from export_analyse import ecrire_descriptions, lire_descriptions, resultat_plan, resultat_refus
from sonder_video import DOSSIER_OUT, ErreurSondage, chemin_sortie

URL_DEFAUT = "http://127.0.0.1:8080"
PROMPT = Path(__file__).parent / "prompt_video.md"
TYPES_VIDEO = {".mp4": "video/mp4", ".mov": "video/quicktime", ".mkv": "video/x-matroska",
               ".webm": "video/webm", ".avi": "video/x-msvideo", ".mpg": "video/mpeg", ".mpeg": "video/mpeg"}


class PlanRefuse(Exception):
    """Le serveur a refusé ce plan précis (trop de jetons, format illisible…) : on le note et on passe au suivant."""

    def __init__(self, message: str, details: dict):
        super().__init__(message)
        self.details = details


# ───────────────────────── interroger le modèle ─────────────────────────

def demander(url: str, prompt: str, video: Path) -> tuple[str, str, dict]:
    """Envoie le prompt et la vidéo du plan au serveur (API compatible OpenAI).
    Renvoie (réponse, nom du modèle, jetons utilisés)."""
    type_video = TYPES_VIDEO.get(video.suffix.lower(), "video/mp4")
    contenu = [
        {"type": "text", "text": prompt},
        {"type": "video_url",
         "video_url": {"url": f"data:{type_video};base64," + base64.b64encode(video.read_bytes()).decode()}},
    ]
    corps = json.dumps({
        "messages": [{"role": "user", "content": contenu}],
        "temperature": 0.2,
        "max_tokens": 600,
        "response_format": {"type": "json_object"},
    }).encode("utf-8")
    requete = urllib.request.Request(f"{url}/v1/chat/completions", data=corps,
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(requete, timeout=900) as reponse:
            donnees = json.loads(reponse.read())
    except urllib.error.HTTPError as erreur:
        # 400 : le serveur répond mais refuse ce plan (ex. « exceed_context_size_error ») -> erreur propre au plan
        try:
            details = json.loads(erreur.read()).get("error", {})
        except (json.JSONDecodeError, AttributeError):
            details = {}
        if erreur.code == 400:
            raise PlanRefuse(details.get("message", str(erreur)), details) from erreur
        raise ErreurSondage(f"le serveur du modèle a répondu {erreur.code} : {details.get('message', erreur)}") from erreur
    except urllib.error.URLError as erreur:
        raise ErreurSondage(f"le serveur du modèle ne répond pas ({url}) : {erreur}") from erreur
    return donnees["choices"][0]["message"]["content"], donnees.get("model", ""), donnees.get("usage", {})


# ───────────────────────── un dossier de plans ─────────────────────────

def decrire_plan(url: str, modele_prompt: str, dossier: Path, plan: dict) -> tuple[dict, str]:
    """Un plan -> son résultat (analyse, ou erreur si le serveur l'a refusé) et le nom du modèle."""
    debut = time.perf_counter()
    prompt = modele_prompt.format(duree=f"{plan['duree_s']:.1f}")
    try:
        reponse, modele, usage = demander(url, prompt, dossier / plan["fichier"])   # déjà en version légère
    except PlanRefuse as refus:
        return resultat_refus(plan, str(refus), refus.details), ""
    return resultat_plan(plan, reponse, usage, time.perf_counter() - debut), modele


def decrire_dossier(dossier: Path, url: str, ecraser: bool) -> None:
    """Décrit chaque plan listé dans decoupage.json ; écrit descriptions.json après chaque plan (reprise possible)."""
    decoupage = json.loads((dossier / "decoupage.json").read_text(encoding="utf-8"))
    sortie = dossier / "descriptions.json"
    deja = {} if ecraser else lire_descriptions(sortie)
    modele_prompt = PROMPT.read_text(encoding="utf-8")

    print(f"{dossier.name} : {len(decoupage['plans'])} plan(s)")
    resultats, modele = [], ""
    for plan in decoupage["plans"]:
        precedent = deja.get(plan["fichier"])
        if precedent and precedent.get("analyse"):
            print(f"  plan {plan['numero']:>3} : déjà décrit")
            resultats.append(precedent)
            continue

        resultat, modele_plan = decrire_plan(url, modele_prompt, dossier, plan)
        modele = modele_plan or modele
        resultats.append(resultat)
        if resultat["analyse"]:
            print(f"  plan {plan['numero']:>3} : {resultat['analyse'].get('description', '')[:110]}")
        else:
            print(f"  plan {plan['numero']:>3} : NON DÉCRIT ({resultat['erreur']['type']}) {resultat['erreur']['message'][:90]}")

        ecrire_descriptions(sortie, decoupage["video"], modele, PROMPT.name, resultats)

    refuses = sum(1 for r in resultats if not r["analyse"])
    print(f"  -> {sortie}" + (f"  ({refuses} plan(s) non décrit(s))" if refuses else ""))


def main() -> None:
    parser = argparse.ArgumentParser(description="Fait décrire chaque plan découpé (out/) par le modèle de vision.")
    parser.add_argument("dossiers", type=Path, nargs="*",
                        help="dossier(s) de plans dans out/ (défaut : tous les dossiers qui ont un decoupage.json)")
    parser.add_argument("--url", default=URL_DEFAUT, help=f"serveur du modèle (défaut {URL_DEFAUT})")
    parser.add_argument("--ecraser", action="store_true", help="redécrire les plans déjà décrits")
    args = parser.parse_args()

    dossiers = [chemin_sortie(d) for d in args.dossiers] or sorted(p.parent for p in DOSSIER_OUT.glob("*/decoupage.json"))
    if not dossiers:
        sys.exit(f"Rien à décrire : aucun dossier de plans dans {DOSSIER_OUT} (lancez d'abord decouper.py).")
    try:
        for dossier in dossiers:
            if not (dossier / "decoupage.json").exists():
                print(f"{dossier} : pas de decoupage.json, ignoré")
                continue
            decrire_dossier(dossier, args.url.rstrip("/"), args.ecraser)
    except ErreurSondage as erreur:
        sys.exit(f"Erreur : {erreur}")


if __name__ == "__main__":
    main()
