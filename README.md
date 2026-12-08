# Rivélia vidéo

Outils pour analyser et préparer des vidéos (découpe, orientation, analyse par IA).

## Backend

Les vidéos à traiter se posent dans `backend/in/`, et tout ce que les scripts produisent va dans `backend/out/`.
Un simple nom de fichier (`video.mp4`) est donc cherché dans `in/`, un nom de sortie (`plans.json`) est rangé dans `out/` ;
un chemin complet (`C:\Users\...\video.mp4`) est toujours pris tel quel. Ces deux dossiers ne partent pas sur Git.

`backend/sonder_video.py` : toutes les informations d'un fichier vidéo, sans le modifier
(fichier, conteneur, flux vidéo / audio / sous-titres, métadonnées, chapitres).

```bash
cd backend
python sonder_video.py chemin/vers/video.mp4
python sonder_video.py video.mp4 --json rapport.json
```

`backend/plans.py` : repère les changements de plan (coupures) et donne la liste des plans,
avec une vignette par plan si on le demande. Les bandes noires (vidéo verticale dans un cadre 16:9…)
sont retirées pour l'analyse, sinon elles masquent les coupures.
Elle lit aussi le contexte du modèle chargé (serveur llama.cpp, `--url`, port 8080 par défaut), calcule la durée max
d'un plan pour ce modèle et marque les plans trop longs : decouper.py les coupe en morceaux (video_plan_013-1.mp4…).

```bash
python plans.py video.mp4
python plans.py video.mp4 --seuil 0.25 --vignettes images_plans --json plans.json
```

`backend/decouper.py` : découpe la vidéo en un fichier par plan (plans trouvés par plans.py), à l'image près,
directement en version légère pour le modèle (sans bandes noires, 640 px max, 10 images/s max, sans son),
plus un récapitulatif `decoupage.json`. La vidéo d'origine n'est jamais modifiée.

```bash
python decouper.py video.mp4                       (dossier out/video_plans/)
python decouper.py video.mp4 --plans plans.json    (liste corrigée ; "garder": false pour sauter un plan)
```

`backend/import_video.py` : envoie chaque plan découpé (dossiers `*_plans` de `out/`) au modèle de vision
(llama.cpp, port 8080 par défaut) avec le prompt `backend/prompt_video.md`, et enregistre ses réponses dans
`descriptions.json` à côté des plans. Chaque plan est envoyé tel quel, en vidéo. Un plan refusé par le modèle
(trop long pour son contexte…) est noté avec son erreur, et les autres continuent.
`backend/export_analyse.py` fait le traitement après le modèle : lire sa réponse, en faire le résultat du plan
et écrire `descriptions.json`.

```bash
python import_video.py                       (tous les dossiers de plans de out/)
python import_video.py video_plans           (un seul dossier)
```

Il faut FFmpeg (ffmpeg et ffprobe) dans le PATH.
