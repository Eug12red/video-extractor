"""Sonder une vidéo : tout ce qu'on peut savoir d'un fichier vidéo sans le modifier
(fichier, conteneur, flux vidéo / audio / sous-titres, métadonnées, chapitres).
Les informations viennent de ffprobe (livré avec FFmpeg).

Utilisation :
    python sonder_video.py chemin/vers/video.mp4
    python sonder_video.py video.mp4 --json rapport.json      (enregistre aussi le rapport)
    python sonder_video.py video.mp4 --compter-images        (compte les images une à une : exact mais lent)
    python sonder_video.py video.mp4 --brut                  (affiche la réponse complète de ffprobe)
"""
import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime
from fractions import Fraction
from pathlib import Path


class ErreurSondage(Exception):
    """Un problème à expliquer à l'utilisateur (fichier introuvable, ffprobe absent, fichier illisible…)."""


# ───────────────────────── dossiers d'entrée et de sortie ─────────────────────────

DOSSIER_IN = Path(__file__).parent / "in"     # les vidéos à traiter
DOSSIER_OUT = Path(__file__).parent / "out"   # tout ce que les scripts produisent


def chemin_entree(video: Path) -> Path:
    """Un simple nom de fichier (« film.mp4 ») est cherché dans in/ ; un chemin complet est pris tel quel."""
    if video.is_absolute() or video.exists():
        return video
    return DOSSIER_IN / video


def chemin_sortie(chemin: Path) -> Path:
    """Un chemin relatif (« rapport.json ») est rangé dans out/ ; un chemin complet est pris tel quel."""
    if chemin.is_absolute():
        return chemin
    (DOSSIER_OUT / chemin).parent.mkdir(parents=True, exist_ok=True)
    return DOSSIER_OUT / chemin


# ───────────────────────── interroger ffprobe ─────────────────────────

def trouver_ffprobe() -> str:
    chemin = shutil.which("ffprobe")
    if chemin is None:
        raise ErreurSondage("ffprobe est introuvable : installez FFmpeg et ajoutez son dossier bin au PATH.")
    return chemin


def lancer_ffprobe(video: Path, compter_images: bool = False) -> dict:
    """Toutes les informations de ffprobe sur la vidéo, en JSON."""
    commande = [trouver_ffprobe(), "-v", "error", "-print_format", "json",
                "-show_format", "-show_streams", "-show_chapters"]
    if compter_images:
        commande.append("-count_frames")   # lit toute la vidéo : nombre d'images exact, mais lent
    commande.append(str(video))
    resultat = subprocess.run(commande, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if resultat.returncode != 0:
        raise ErreurSondage(f"ffprobe ne sait pas lire ce fichier : {resultat.stderr.strip() or 'erreur inconnue'}")
    return json.loads(resultat.stdout)


# ───────────────────────── petits outils de lecture ─────────────────────────

def nombre(valeur) -> float | None:
    """« 30000/1001 » -> 29.97 ; « 12.5 » -> 12.5 ; vide ou « 0/0 » -> None."""
    if valeur in (None, "", "N/A", "0/0"):
        return None
    try:
        return float(Fraction(str(valeur)))
    except (ValueError, ZeroDivisionError):
        return None


def entier(valeur) -> int | None:
    try:
        return int(valeur)
    except (TypeError, ValueError):
        return None


def duree_lisible(secondes: float | None) -> str | None:
    if secondes is None:
        return None
    h, reste = divmod(secondes, 3600)
    m, s = divmod(reste, 60)
    return f"{int(h):02d}:{int(m):02d}:{s:06.3f}"


def taille_lisible(octets: int | None) -> str | None:
    if octets is None:
        return None
    for unite in ("o", "Ko", "Mo", "Go"):
        if octets < 1024 or unite == "Go":
            return f"{octets:.1f} {unite}" if unite != "o" else f"{octets} o"
        octets /= 1024


def debit_lisible(bits_par_seconde) -> str | None:
    valeur = nombre(bits_par_seconde)
    if valeur is None:
        return None
    return f"{valeur / 1_000_000:.2f} Mb/s" if valeur >= 1_000_000 else f"{valeur / 1000:.0f} kb/s"


def rotation(flux: dict) -> int:
    """Rotation demandée au lecteur (téléphones) : dans « side_data_list » (récent) ou l'étiquette « rotate » (ancien)."""
    for donnee in flux.get("side_data_list", []):
        if "rotation" in donnee:
            return int(float(donnee["rotation"]))
    return int(flux.get("tags", {}).get("rotate", 0) or 0)


# ───────────────────────── le rapport ─────────────────────────

def infos_fichier(video: Path) -> dict:
    stat = video.stat()
    return {
        "nom": video.name,
        "dossier": str(video.parent.resolve()),
        "extension": video.suffix.lower(),
        "taille_octets": stat.st_size,
        "taille": taille_lisible(stat.st_size),
        "modifie_le": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
        "cree_le": datetime.fromtimestamp(stat.st_ctime).isoformat(timespec="seconds"),
    }


def infos_conteneur(fmt: dict) -> dict:
    duree = nombre(fmt.get("duration"))
    return {
        "format": fmt.get("format_name"),
        "format_complet": fmt.get("format_long_name"),
        "duree_s": duree,
        "duree": duree_lisible(duree),
        "debit_total": debit_lisible(fmt.get("bit_rate")),
        "nombre_de_flux": fmt.get("nb_streams"),
        "metadonnees": fmt.get("tags", {}),   # titre, date de tournage, appareil, logiciel, lieu…
    }


def infos_video(flux: dict) -> dict:
    largeur, hauteur = flux.get("width"), flux.get("height")
    angle = rotation(flux)
    # Ce que voit le spectateur : un quart de tour échange largeur et hauteur
    affichee = (hauteur, largeur) if angle % 180 else (largeur, hauteur)
    ips = nombre(flux.get("avg_frame_rate")) or nombre(flux.get("r_frame_rate"))
    duree = nombre(flux.get("duration"))
    return {
        "index": flux.get("index"),
        "codec": flux.get("codec_name"),
        "codec_complet": flux.get("codec_long_name"),
        "profil": flux.get("profile"),
        # ffprobe donne le niveau H.264 multiplié par 10 (31 = niveau 3.1) ; les autres codecs, tel quel
        "niveau": (flux["level"] / 10 if flux.get("codec_name") == "h264" and isinstance(flux.get("level"), int)
                   and flux["level"] > 0 else flux.get("level")),
        "resolution": f"{largeur}x{hauteur}" if largeur and hauteur else None,
        "resolution_affichee": f"{affichee[0]}x{affichee[1]}" if largeur and hauteur else None,
        "orientation": ("portrait" if affichee[1] > affichee[0] else "paysage" if affichee[0] > affichee[1] else "carré")
                       if largeur and hauteur else None,
        "rotation_degres": angle,
        "rapport_affichage": flux.get("display_aspect_ratio"),
        "rapport_pixel": flux.get("sample_aspect_ratio"),
        "images_par_seconde": round(ips, 3) if ips else None,
        "images_par_seconde_nominal": flux.get("r_frame_rate"),
        "nombre_images": entier(flux.get("nb_read_frames")) or entier(flux.get("nb_frames"))
                         or (round(duree * ips) if duree and ips else None),
        "nombre_images_exact": "nb_read_frames" in flux,
        "duree": duree_lisible(duree),
        "debit": debit_lisible(flux.get("bit_rate")),
        "format_pixels": flux.get("pix_fmt"),
        "bits_par_composante": entier(flux.get("bits_per_raw_sample")),
        "espace_couleur": flux.get("color_space"),
        "primaires_couleur": flux.get("color_primaries"),
        "transfert_couleur": flux.get("color_transfer"),
        "plage_couleur": flux.get("color_range"),
        "hdr": flux.get("color_transfer") in ("smpte2084", "arib-std-b67"),
        "balayage": {"progressive": "progressif", "tt": "entrelacé", "bb": "entrelacé",
                     "tb": "entrelacé", "bt": "entrelacé"}.get(flux.get("field_order"), flux.get("field_order")),
        "langue": flux.get("tags", {}).get("language"),
        "metadonnees": flux.get("tags", {}),
    }


def infos_audio(flux: dict) -> dict:
    return {
        "index": flux.get("index"),
        "codec": flux.get("codec_name"),
        "codec_complet": flux.get("codec_long_name"),
        "profil": flux.get("profile"),
        "canaux": flux.get("channels"),
        "disposition": flux.get("channel_layout"),
        "frequence_hz": entier(flux.get("sample_rate")),
        "format_echantillons": flux.get("sample_fmt"),
        "debit": debit_lisible(flux.get("bit_rate")),
        "duree": duree_lisible(nombre(flux.get("duration"))),
        "langue": flux.get("tags", {}).get("language"),
        "metadonnees": flux.get("tags", {}),
    }


def infos_autre(flux: dict) -> dict:
    return {
        "index": flux.get("index"),
        "type": flux.get("codec_type"),
        "codec": flux.get("codec_name"),
        "langue": flux.get("tags", {}).get("language"),
        "metadonnees": flux.get("tags", {}),
    }


def sonder(video: Path, compter_images: bool = False) -> dict:
    """Le rapport complet d'une vidéo (dictionnaire prêt à afficher ou à enregistrer en JSON)."""
    if not video.is_file():
        raise ErreurSondage(f"Fichier introuvable : {video}")
    brut = lancer_ffprobe(video, compter_images)
    flux = brut.get("streams", [])
    videos = [f for f in flux if f.get("codec_type") == "video" and not f.get("disposition", {}).get("attached_pic")]
    return {
        "fichier": infos_fichier(video),
        "conteneur": infos_conteneur(brut.get("format", {})),
        "video": [infos_video(f) for f in videos],
        "audio": [infos_audio(f) for f in flux if f.get("codec_type") == "audio"],
        # pochettes, sous-titres, pistes de données (GPS, horodatage…)
        "autres": [infos_autre(f) for f in flux if f not in videos and f.get("codec_type") != "audio"],
        "chapitres": [{"titre": c.get("tags", {}).get("title"), "debut": duree_lisible(nombre(c.get("start_time"))),
                       "fin": duree_lisible(nombre(c.get("end_time")))} for c in brut.get("chapters", [])],
        "sonde_le": datetime.now().isoformat(timespec="seconds"),
        "_ffprobe": brut,   # la réponse complète, pour ce qui n'est pas résumé ci-dessus
    }


# ───────────────────────── affichage ─────────────────────────

LONGUEUR_MAX_AFFICHEE = 160   # au-delà, la valeur est coupée à l'écran (elle reste entière dans le fichier --json)


def court(valeur) -> str:
    texte = str(valeur)
    if len(texte) <= LONGUEUR_MAX_AFFICHEE:
        return texte
    return f"{texte[:LONGUEUR_MAX_AFFICHEE]}… ({len(texte)} caractères, entier avec --json)"


def afficher(rapport: dict) -> None:
    def bloc(titre: str, donnees: dict) -> None:
        print(f"\n── {titre} " + "─" * max(0, 60 - len(titre)))
        for cle, valeur in donnees.items():
            if valeur in (None, "", {}, []):
                continue
            if isinstance(valeur, dict):
                print(f"  {cle} :")
                for k, v in valeur.items():
                    print(f"      {k} : {court(v)}")
            else:
                print(f"  {cle} : {court(valeur)}")

    bloc("Fichier", rapport["fichier"])
    bloc("Conteneur", rapport["conteneur"])
    for i, v in enumerate(rapport["video"], 1):
        bloc(f"Flux vidéo {i}", v)
    for i, a in enumerate(rapport["audio"], 1):
        bloc(f"Flux audio {i}", a)
    if not rapport["audio"]:
        print("\n── Audio : aucun (vidéo muette)")
    for i, autre in enumerate(rapport["autres"], 1):
        bloc(f"Autre flux {i}", autre)
    for i, c in enumerate(rapport["chapitres"], 1):
        bloc(f"Chapitre {i}", c)


def main() -> None:
    parser = argparse.ArgumentParser(description="Toutes les informations d'un fichier vidéo (via ffprobe).")
    parser.add_argument("video", type=Path, help="le fichier vidéo à sonder (un simple nom est cherché dans in/)")
    parser.add_argument("--json", type=Path, help="enregistrer aussi le rapport dans ce fichier JSON (rangé dans out/)")
    parser.add_argument("--compter-images", action="store_true", help="compter les images une à une (exact, mais lent)")
    parser.add_argument("--brut", action="store_true", help="afficher la réponse complète de ffprobe")
    args = parser.parse_args()
    args.video = chemin_entree(args.video)
    if args.json:
        args.json = chemin_sortie(args.json)

    try:
        rapport = sonder(args.video, args.compter_images)
    except ErreurSondage as erreur:
        sys.exit(f"Erreur : {erreur}")

    if args.brut:
        print(json.dumps(rapport["_ffprobe"], ensure_ascii=False, indent=2))
    else:
        afficher(rapport)
    if args.json:
        args.json.write_text(json.dumps(rapport, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nrapport enregistré : {args.json}")


if __name__ == "__main__":
    main()
