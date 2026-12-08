"""Découper une vidéo en un fichier par plan (les plans viennent de plans.py), en version légère pour le modèle.

Utilisation :
    python decouper.py video.mp4                         (vidéo prise dans in/, découpe dans out/video_plans/)
    python decouper.py video.mp4 --sortie dossier        (choisir le dossier de sortie)
    python decouper.py video.mp4 --plans plans.json      (reprendre une liste de plans déjà faite, éventuellement corrigée)

Chaque plan est coupé à l'image près, directement en version légère (petite, sans son) :
c'est ce qu'on envoie au modèle, qui paie en jetons chaque pixel et chaque seconde.
Un plan marqué trop long par plans.py (trop de jetons pour le modèle chargé) est coupé en morceaux égaux :
video_plan_013-1.mp4, video_plan_013-2.mp4…

Dans un fichier --plans, un plan avec "garder": false n'est pas découpé.
La vidéo d'origine n'est jamais modifiée.
"""
import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from plans import (DUREE_MIN_DEFAUT, IPS_MAX_LEGER, SEUIL_DEFAUT, COTE_MAX_LEGER, taille_legere, trouver_ffmpeg,
                   trouver_plans)
from sonder_video import DOSSIER_OUT, ErreurSondage, chemin_entree, chemin_sortie, duree_lisible, sonder

# Version légère : la qualité minimale qui reste bonne pour un modèle de vision (Qwen3-VL, MiniCPM…).
# La taille (COTE_MAX_LEGER) et les images/s (IPS_MAX_LEGER) sont dans plans.py, qui s'en sert pour calculer
# la durée max d'un plan pour le modèle. 640 px sur le grand côté garde lisibles les visages et le texte incrusté.
CRF_LEGER = 28            # compression (18 = très fidèle, 28 = net mais léger, 35+ = artefacts visibles)


def charger_plans(video: Path, fichier_plans: Path | None, seuil: float, duree_min: float) -> list[dict]:
    """Les plans à découper : relus dans un fichier JSON de plans.py, ou détectés maintenant."""
    if fichier_plans:
        donnees = json.loads(fichier_plans.read_text(encoding="utf-8"))
        plans = donnees["plans"] if isinstance(donnees, dict) else donnees
    else:
        plans = trouver_plans(video, seuil, duree_min)["plans"]
    return [p for p in plans if p.get("garder", True)]


def morceaux_du_plan(plan: dict) -> list[dict]:
    """Le plan tel quel, ou, s'il est marqué trop long, ses morceaux égaux (chacun tient dans le contexte du modèle)."""
    nombre = plan.get("morceaux", 1)
    if nombre <= 1:
        return [{**plan, "suffixe": ""}]
    longueur = plan["duree_s"] / nombre
    morceaux = []
    for i in range(nombre):
        debut = plan["debut_s"] + i * longueur
        fin = plan["fin_s"] if i == nombre - 1 else debut + longueur
        morceaux.append({**plan, "debut_s": round(debut, 3), "fin_s": round(fin, 3), "duree_s": round(fin - debut, 3),
                         "debut": duree_lisible(debut), "fin": duree_lisible(fin),
                         "morceau": i + 1, "suffixe": f"-{i + 1}"})
    return morceaux


def couper_plan(video: Path, plan: dict, sortie: Path, largeur: int, hauteur: int, ips: float) -> dict:
    """Un plan -> un fichier léger, coupé à l'image près (réencodé) : petite taille,
    IPS_MAX_LEGER images/s au plus, sans le son. Renvoie la résolution obtenue.
    La fin du plan est l'instant de la 1re image du plan suivant : on s'arrête une demi-image avant,
    sinon FFmpeg arrondit à l'image suivante et le plan déborde d'une image sur le suivant."""
    largeur_l, hauteur_l = taille_legere(largeur, hauteur)
    filtres = [f"scale={largeur_l}:{hauteur_l}", f"fps='min({IPS_MAX_LEGER},source_fps)'"]

    duree = max(plan["duree_s"] - 0.5 / ips, 1 / ips)
    resultat = subprocess.run([trouver_ffmpeg(), "-hide_banner", "-loglevel", "error", "-y",
                               "-ss", f"{plan['debut_s']:.3f}", "-i", str(video), "-t", f"{duree:.4f}",
                               "-map", "0:v:0", "-an", "-vf", ",".join(filtres),
                               "-c:v", "libx264", "-preset", "veryfast", "-crf", str(CRF_LEGER),
                               "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(sortie)],
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
    if resultat.returncode != 0:
        raise ErreurSondage(f"FFmpeg n'a pas pu découper le plan {plan['numero']} : {resultat.stderr.strip()[-300:]}")
    return {"resolution": f"{largeur_l}x{hauteur_l}"}


def decouper(video: Path, dossier: Path, plans: list[dict], ecraser: bool = False) -> list[dict]:
    """Découpe tous les plans ; un plan dont le fichier existe déjà est sauté (sauf ecraser=True)."""
    rapport = sonder(video)
    flux = rapport["video"][0]
    largeur, hauteur = (int(v) for v in flux["resolution"].split("x"))
    ips = flux["images_par_seconde"] or 25.0
    dossier.mkdir(parents=True, exist_ok=True)

    fichiers = []
    for plan in plans:
        if plan.get("trop_long"):
            print(f"  plan {plan['numero']:>3} : trop long pour le modèle ({plan['duree_s']:.2f} s) "
                  f"-> {plan['morceaux']} morceaux")
        for morceau in morceaux_du_plan(plan):
            nom = f"plan {plan['numero']:>3}{morceau['suffixe']:<3}"
            sortie = dossier / f"{video.stem}_plan_{plan['numero']:03d}{morceau['suffixe']}.mp4"
            if sortie.exists() and not ecraser:
                print(f"  {nom}: déjà découpé ({sortie.name})")
            else:
                infos = couper_plan(video, morceau, sortie, largeur, hauteur, ips)
                print(f"  {nom}: {morceau['debut']} -> {morceau['fin']}  ({morceau['duree_s']:.2f} s)  "
                      f"{infos['resolution']}  {sortie.name}")
            fiche = {"numero": plan["numero"], "debut": morceau["debut"], "fin": morceau["fin"],
                     "duree_s": morceau["duree_s"], "fichier": sortie.name}
            if "morceau" in morceau:
                fiche.update(morceau=morceau["morceau"], morceaux=plan["morceaux"])
            fichiers.append(fiche)

    # Le récapitulatif, à côté des fichiers : d'où vient chaque morceau
    (dossier / "decoupage.json").write_text(json.dumps({
        "video": str(video.resolve()),
        "version": (f"légère : grand côté {COTE_MAX_LEGER} px max, {IPS_MAX_LEGER} images/s max, "
                    f"libx264 crf {CRF_LEGER}, sans son"),
        "decoupe_le": datetime.now().isoformat(timespec="seconds"),
        "plans": fichiers,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return fichiers


def main() -> None:
    parser = argparse.ArgumentParser(description="Découpe une vidéo en un fichier léger par plan.")
    parser.add_argument("video", type=Path, help="la vidéo à découper, jamais modifiée (un simple nom est cherché dans in/)")
    parser.add_argument("--sortie", type=Path, help="dossier des fichiers découpés (défaut : out/<nom de la vidéo>_plans)")
    parser.add_argument("--plans", type=Path, help="liste de plans déjà faite (fichier --json de plans.py, cherché dans out/)")
    parser.add_argument("--seuil", type=float, default=SEUIL_DEFAUT, help="si les plans sont détectés maintenant : sensibilité")
    parser.add_argument("--duree-min", type=float, default=DUREE_MIN_DEFAUT, help="si les plans sont détectés maintenant : durée minimale")
    parser.add_argument("--ecraser", action="store_true", help="refaire les plans déjà découpés")
    args = parser.parse_args()

    args.video = chemin_entree(args.video)
    if args.plans:
        args.plans = chemin_sortie(args.plans)
    dossier = chemin_sortie(args.sortie) if args.sortie else DOSSIER_OUT / f"{args.video.stem}_plans"
    try:
        plans = charger_plans(args.video, args.plans, args.seuil, args.duree_min)
        print(f"{len(plans)} plan(s) à découper -> {dossier}")
        fichiers = decouper(args.video, dossier, plans, args.ecraser)
    except ErreurSondage as erreur:
        sys.exit(f"Erreur : {erreur}")
    duree = sum(f["duree_s"] for f in fichiers)
    print(f"\n{len(fichiers)} fichier(s), {duree_lisible(duree)} au total ; récapitulatif : {dossier / 'decoupage.json'}")


if __name__ == "__main__":
    main()
