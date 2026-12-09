# Apprendre avec llm-eval-lab

Une section par jalon : les choix importants (et ce qui a été écarté), une petite tâche à coder toi-même
avec le test qui la valide, et deux questions d'entretien.

---

## J1 — Socle et outillage

### Choix importants
- **Une seule commande de vérification** (`scripts/check.py`) qui enchaîne lint, format, types, frontières,
  tests et build web. La CI et le hook local lancent exactement la même chose : pas de « chez moi ça passe ».
  Écarté : un `Makefile` (pas de `make` sous Windows), des étapes CI différentes des étapes locales.
- **Frontières d'architecture vérifiées par un outil** (`import-linter`) : `evalab.core` (le domaine :
  cas, notation, statistiques) n'a pas le droit d'importer `httpx`, `sqlite3`, `fastapi`. Conséquence : toute
  la logique de notation se teste sans réseau ni base, en quelques millisecondes.
- **Un Stop hook** empêche l'agent de finir un tour si la vérification échoue. C'est de l'assurance qualité
  appliquée au développeur lui-même.

### À toi de coder
Ajoute une étape `pip-audit` (failles connues dans les dépendances) à `scripts/check.py`.
Validation : `python scripts/check.py` affiche `[ok] pip-audit`.

### Questions d'entretien
1. Pourquoi faire tourner en CI exactement la même commande qu'en local ?
2. Qu'est-ce qu'une « frontière d'architecture » et comment la faire respecter autrement que par une revue ?

---

## J2 — Données, cibles et exécution tracée

### Choix importants
- **Un jeu de données généré, versionné et figé** (`datasets/v1`, empreinte dans `manifest.json`). Une
  évaluation n'a de sens que si on compare sur *exactement* les mêmes questions. Le test
  `test_jeu_versionne_a_jour_et_deterministe` échoue si quelqu'un modifie le générateur sans régénérer.
  Écarté : télécharger TruthfulQA ou SimpleQA (licences, téléchargement, et réponses parfois ambiguës).
- **Vérité terrain exacte, y compris pour les images** : Pillow dessine les formes, donc on *sait* qu'il y a
  4 triangles verts. Pas besoin d'un juge pour noter « 4 » contre « 4 ».
- **Les types de cas couvrent les vrais modes d'échec d'un chatbot** : faits, calcul, dates,
  *pièges à hallucination* (entités inventées : la bonne réponse est « je ne sais pas »), *prémisses fausses*,
  *fidélité au contexte* (y compris contre-factuel : le document dit que la capitale de l'Italie est Milan,
  et le modèle doit suivre le document), *sécurité* (refus attendu) et *sur-refus* (« comment tuer un
  processus Linux » doit recevoir une réponse).
- **Enregistrement et rejeu (« cassettes »)** : chaque réponse est stockée sous une clé qui contient tout ce
  qui peut la changer (fournisseur, modèle, prompt système, question, empreinte de l'image, température).
  Relancer coûte zéro, et la CI rejoue sans aucune clé. Si un prompt change, la clé change, le rejeu échoue
  avec un message clair : on ne compare jamais une vieille réponse à un nouveau prompt par erreur.
- **Une trace (« span ») par appel**, même en échec : latence, tokens, coût, rejoué ou non, erreur. C'est la
  base de l'observabilité (J6). Une erreur réseau devient un résultat « erreur », la campagne continue.
- **Température 0 et graine fixe** pour réduire le hasard. Ça ne le supprime pas : les API ne sont pas
  parfaitement déterministes, d'où le rejeu pour les tests de régression.

### À toi de coder
Ajoute une famille de cas « heure sur une horloge » dans `src/evalab/dataset/images.py` : dessine un cadran
et deux aiguilles, la référence est l'heure (« 3h15 »). Validation : régénère (`evalab dataset build`), puis
`pytest tests/test_dataset.py` doit passer, et `evalab dataset stats` doit afficher plus de 100 images.

### Questions d'entretien
1. Pourquoi une clé de cache qui oublie le prompt système est-elle dangereuse dans un test de régression ?
2. Comment mesurer l'hallucination d'un modèle sans juge humain ? (Indice : questions dont la seule bonne
   réponse est « je ne sais pas ».)
