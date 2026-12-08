"""Repérer les changements de plan d'une vidéo (les coupures entre deux plans).
FFmpeg mesure, pour chaque image, à quel point elle diffère de la précédente (« score de scène », de 0 à 1) :
une coupure franche fait bondir ce score. Au-dessus du seuil, on note une coupure.

Utilisation :
    python plans.py chemin/vers/video.mp4
    python plans.py video.mp4 --seuil 0.25               (plus sensible : plus de coupures trouvées)
    python plans.py video.mp4 --vignettes dossier_images (une image au début de chaque plan)
    python plans.py video.mp4 --json plans.json          (enregistre la liste des plans)
    python plans.py video.mp4 --url http://127.0.0.1:8081 (le serveur du modèle qui analysera les plans)

Les plans trop longs pour le contexte du modèle chargé sont marqués (« trop_long », « morceaux ») :
decouper.py les coupe alors en morceaux qui tiennent dans le contexte.
"""
import argparse
import json
import re
import shutil
import math
import subprocess
import sys
import urllib.request
from pathlib import Path

from sonder_video import ErreurSondage, chemin_entree, chemin_sortie, duree_lisible, sonder

SEUIL_DEFAUT = 0.2        # 0 à 1 : plus bas = plus sensible. 0.3 ratait les coupures entre deux plans du même décor (scores 0.21 à 0.29)
DUREE_MIN_DEFAUT = 0.5    # secondes : deux coupures plus rapprochées comptent pour une seule (flash, image parasite)

# Version légère envoyée au modèle (decouper.py) : grand côté réduit, images/s plafonnées
COTE_MAX_LEGER = 640      # pixels, grand côté
IPS_MAX_LEGER = 10        # images/s : le serveur en prélève moins que ça, inutile d'en garder plus

# Coût d'une vidéo pour le modèle (Qwen3-VL) : ~1 jeton par carré de 32x32 pixels, pour chaque « image modèle ».
# Mesuré sur le serveur : 1920x1080 pendant 31,9 s = 132 817 jetons, soit ~2 images modèle par seconde
# (le serveur prélève des images et les fusionne deux par deux).
URL_MODELE_DEFAUT = "http://127.0.0.1:8080"
PIXELS_PAR_JETON = 32
IMAGES_MODELE_PAR_SECONDE = 2.1     # mesuré (4163 jetons/s ÷ 2040 jetons par image), arrondi au-dessus
RESERVE_JETONS = 1500               # le prompt (~300) + la réponse (600 max) + une marge
MARGE_SECURITE = 0.9                # on ne remplit le contexte qu'à 90 % : l'estimation n'est pas exacte


def trouver_ffmpeg() -> str:
    chemin = shutil.which("ffmpeg")
    if chemin is None:
        raise ErreurSondage("ffmpeg est introuvable : installez FFmpeg et ajoutez son dossier bin au PATH.")
    return chemin


def detecter_coupures(video: Path, seuil: float, debut: float | None = None, fin: float | None = None) -> list[dict]:
    """Les instants où l'image change brutalement : [{temps, score}], dans l'ordre.
    La vidéo est réduite à 320 px de large pour l'analyse : beaucoup plus rapide, même résultat pour les coupures.
    debut / fin limitent l'analyse à un passage."""
    filtre = f"scale=320:-2,select='gt(scene,{seuil})',metadata=print:file=-"
    passage = ["-ss", f"{debut:.3f}", "-to", f"{fin:.3f}"] if debut is not None and fin is not None else []
    commande = [trouver_ffmpeg(), "-hide_banner", "-nostats", *passage, "-i", str(video),
                "-an", "-vf", filtre, "-f", "null", "-"]
    resultat = subprocess.run(commande, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if resultat.returncode != 0:
        raise ErreurSondage(f"FFmpeg n'a pas pu analyser la vidéo : {resultat.stderr.strip()[-300:]}")

    # FFmpeg écrit, pour chaque image retenue : « frame:… pts:… pts_time:12.4 » puis « lavfi.scene_score=0.45 »
    coupures, temps = [], None
    for ligne in resultat.stdout.splitlines():
        trouve = re.search(r"pts_time:([\d.]+)", ligne)
        if trouve:
            temps = float(trouve.group(1))
            continue
        trouve = re.search(r"lavfi\.scene_score=([\d.]+)", ligne)
        if trouve and temps is not None:
            # avec -ss, FFmpeg compte le temps à partir du début du passage : on remet l'heure de la vidéo
            coupures.append({"temps": round(temps + (debut or 0.0), 3), "score": round(float(trouve.group(1)), 3)})
            temps = None
    return coupures


def regrouper(coupures: list[dict], duree_min: float) -> list[dict]:
    """Supprime les coupures trop proches de la précédente (on garde la plus franche des deux)."""
    gardees: list[dict] = []
    for coupure in coupures:
        if gardees and coupure["temps"] - gardees[-1]["temps"] < duree_min:
            if coupure["score"] > gardees[-1]["score"]:
                gardees[-1] = coupure
            continue
        gardees.append(coupure)
    return gardees


def decouper_en_plans(coupures: list[dict], duree_totale: float, duree_min: float) -> list[dict]:
    """Les coupures -> la liste des plans : du début à la 1re coupure, d'une coupure à la suivante, puis jusqu'à la fin."""
    bornes = [0.0] + [c["temps"] for c in coupures if duree_min <= c["temps"] <= duree_totale - duree_min] + [duree_totale]
    scores = {c["temps"]: c["score"] for c in coupures}
    plans = []
    for numero, (debut, fin) in enumerate(zip(bornes, bornes[1:]), 1):
        plans.append({
            "numero": numero,
            "debut_s": round(debut, 3),
            "fin_s": round(fin, 3),
            "duree_s": round(fin - debut, 3),
            "debut": duree_lisible(debut),
            "fin": duree_lisible(fin),
            "score_coupure": scores.get(debut),   # force de la coupure qui ouvre ce plan (None pour le 1er)
        })
    return plans


def extraire_vignettes(video: Path, plans: list[dict], dossier: Path) -> None:
    """Une image par plan, prise un peu après son début (pour éviter l'image de transition)."""
    dossier.mkdir(parents=True, exist_ok=True)
    for plan in plans:
        instant = plan["debut_s"] + min(0.5, plan["duree_s"] / 2)
        sortie = dossier / f"plan_{plan['numero']:03d}.jpg"
        subprocess.run([trouver_ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{instant:.3f}",
                        "-i", str(video), "-frames:v", "1", "-vf", "scale=480:-2", str(sortie)], check=True)
        plan["vignette"] = str(sortie)


# ───────────────────────── limite du modèle ─────────────────────────

def contexte_modele(url: str = URL_MODELE_DEFAUT) -> tuple[int, str] | None:
    """(taille du contexte en jetons, nom du modèle) du serveur llama.cpp, ou None s'il ne répond pas."""
    try:
        with urllib.request.urlopen(f"{url}/props", timeout=5) as reponse:
            props = json.loads(reponse.read())
        return props["default_generation_settings"]["n_ctx"], Path(props.get("model_path", "")).stem
    except (OSError, KeyError, ValueError):
        return None


def taille_legere(largeur: int, hauteur: int) -> tuple[int, int]:
    """La taille de la version légère : grand côté à COTE_MAX_LEGER px au plus."""
    echelle = min(1.0, COTE_MAX_LEGER / max(largeur, hauteur))   # on réduit, on n'agrandit jamais
    return int(largeur * echelle) // 2 * 2, int(hauteur * echelle) // 2 * 2   # pairs (exigé par H.264)


def duree_max_plan(contexte: int, largeur: int, hauteur: int) -> float:
    """La durée (s) de vidéo légère qui tient dans le contexte du modèle."""
    l, h = taille_legere(largeur, hauteur)
    jetons_par_image = math.ceil(l / PIXELS_PAR_JETON) * math.ceil(h / PIXELS_PAR_JETON)
    jetons_par_seconde = jetons_par_image * IMAGES_MODELE_PAR_SECONDE
    return (contexte - RESERVE_JETONS) * MARGE_SECURITE / jetons_par_seconde


def marquer_plans_longs(plans: list[dict], duree_max: float) -> int:
    """Marque les plans plus longs que duree_max : « trop_long » et le nombre de « morceaux » égaux
    qui tiennent chacun dans le contexte. Renvoie le nombre de plans marqués."""
    marques = 0
    for plan in plans:
        morceaux = max(1, math.ceil(plan["duree_s"] / duree_max))
        plan["trop_long"] = morceaux > 1
        plan["morceaux"] = morceaux
        marques += plan["trop_long"]
    return marques


def trouver_plans(video: Path, seuil: float = SEUIL_DEFAUT, duree_min: float = DUREE_MIN_DEFAUT,
                  url_modele: str | None = URL_MODELE_DEFAUT) -> dict:
    """Le résultat complet : la vidéo, les réglages utilisés et la liste des plans."""
    rapport = sonder(video)   # vérifie que le fichier est une vidéo lisible, et donne sa durée
    duree = rapport["conteneur"]["duree_s"]
    if not rapport["video"] or not duree:
        raise ErreurSondage("Ce fichier n'a pas de flux vidéo, ou sa durée est inconnue.")
    largeur, hauteur = (int(v) for v in rapport["video"][0]["resolution"].split("x"))

    # 1. les coupures de la vidéo entière, puis la liste des plans
    coupures = regrouper(detecter_coupures(video, seuil), duree_min)
    plans = decouper_en_plans(coupures, duree, duree_min)

    # 2. la limite du modèle chargé : les plans trop longs sont marqués pour être coupés en morceaux
    limite = None
    serveur = contexte_modele(url_modele) if url_modele else None
    if serveur:
        contexte, modele = serveur
        duree_max = duree_max_plan(contexte, largeur, hauteur)
        limite = {"modele": modele, "contexte_jetons": contexte, "duree_max_s": round(duree_max, 1),
                  "plans_trop_longs": marquer_plans_longs(plans, duree_max)}

    return {
        "video": str(video.resolve()),
        "duree": rapport["conteneur"]["duree"],
        "seuil": seuil,
        "duree_min_s": duree_min,
        "limite_modele": limite,
        "plans": plans,
    }


def afficher(resultat: dict) -> None:
    plans = resultat["plans"]
    print(f"{len(plans)} plan(s) dans {Path(resultat['video']).name} ({resultat['duree']}, seuil {resultat['seuil']})")
    limite = resultat["limite_modele"]
    if limite:
        print(f"modèle {limite['modele']} : contexte {limite['contexte_jetons']} jetons -> "
              f"{limite['duree_max_s']} s max par plan ({limite['plans_trop_longs']} plan(s) trop long(s))")
    else:
        print("modèle injoignable : durée max par plan non vérifiée")
    print()
    print("  n°   début          fin            durée     force de la coupure")
    for p in plans:
        force = f"{p['score_coupure']:.2f}" if p["score_coupure"] is not None else "(début)"
        long = f"   TROP LONG -> {p['morceaux']} morceaux" if p.get("trop_long") else ""
        print(f"  {p['numero']:>3}  {p['debut']}  {p['fin']}  {p['duree_s']:>7.2f} s  {force:<8}{long}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Repère les changements de plan d'une vidéo.")
    parser.add_argument("video", type=Path, help="le fichier vidéo (un simple nom est cherché dans in/)")
    parser.add_argument("--seuil", type=float, default=SEUIL_DEFAUT,
                        help=f"sensibilité de 0 à 1 (défaut {SEUIL_DEFAUT}) : plus bas = plus de coupures")
    parser.add_argument("--duree-min", type=float, default=DUREE_MIN_DEFAUT,
                        help=f"durée minimale d'un plan en secondes (défaut {DUREE_MIN_DEFAUT})")
    parser.add_argument("--vignettes", type=Path, help="dossier où enregistrer une image par plan (rangé dans out/)")
    parser.add_argument("--json", type=Path, help="enregistrer la liste des plans dans ce fichier JSON (rangé dans out/)")
    parser.add_argument("--url", default=URL_MODELE_DEFAUT,
                        help=f"serveur du modèle, pour sa limite de contexte (défaut {URL_MODELE_DEFAUT})")
    args = parser.parse_args()
    args.video = chemin_entree(args.video)
    if args.vignettes:
        args.vignettes = chemin_sortie(args.vignettes)
    if args.json:
        args.json = chemin_sortie(args.json)

    try:
        resultat = trouver_plans(args.video, args.seuil, args.duree_min, args.url)
        if args.vignettes:
            extraire_vignettes(args.video, resultat["plans"], args.vignettes)
    except ErreurSondage as erreur:
        sys.exit(f"Erreur : {erreur}")

    afficher(resultat)
    if args.vignettes:
        print(f"\nvignettes : {args.vignettes}")
    if args.json:
        args.json.write_text(json.dumps(resultat, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"liste des plans enregistrée : {args.json}")


if __name__ == "__main__":
    main()
