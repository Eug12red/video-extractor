Tu regardes un plan d'une vidéo (un morceau filmé sans coupure). Le plan dure {duree} secondes.

Décris ce plan de façon factuelle : uniquement ce qui est visible, sans deviner ni interpréter.
Ignore les bandes noires et les filigranes de logiciel de montage (par exemple « clideo.com »).

Réponds uniquement avec un objet JSON, sans texte autour, de cette forme :

{{
  "description": "1 à 3 phrases en français : qui ou quoi, ce qui se passe, où",
  "sujet": "le sujet principal en quelques mots",
  "action": "ce qui se passe entre la première et la dernière image, en quelques mots",
  "lieu": "intérieur ou extérieur, et le type de lieu (cuisine, rue, studio…), ou « indéterminé »",
  "cadrage": "très gros plan | gros plan | plan rapproché | plan moyen | plan large | plan d'ensemble",
  "mouvement_camera": "fixe | panoramique | travelling | zoom | caméra à l'épaule | indéterminé",
  "personnes": 0,
  "texte_a_l_ecran": "le texte incrusté lisible (sous-titres, titres), recopié tel quel, ou une chaîne vide"
}}
