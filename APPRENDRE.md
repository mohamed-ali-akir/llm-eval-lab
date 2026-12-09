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

---

## J3 — Notation : contrôles exacts et LLM juge

### Choix importants
- **Trois niveaux de preuve, dans cet ordre** : vérité exacte (« 106 » est dans la réponse), puis LLM juge,
  puis règles à motifs (regex de refus ou d'aveu d'ignorance). Une relecture humaine passe avant tout. Le
  juge ne remplace jamais une vérité connue : sur la campagne de démonstration, il a noté faux un calcul
  pourtant juste, et la note exacte l'a emporté. *N'utilise un LLM juge que là où un contrôle déterministe est
  impossible.*
- **Plusieurs sources par note** : la clé de la table `scores` contient la source. On peut donc noter une même
  campagne avec Gemini, puis Claude, puis qwen, sans rappeler la cible, et comparer les juges entre eux (J4).
  Ce choix est né d'un vrai bug : la note du juge écrasait la note exacte. Il est maintenant couvert par
  `test_une_note_exacte_et_une_note_du_juge_coexistent`, et la base a migré par `PRAGMA user_version`.
- **Une grille, pas une impression** : échelle 0 / 0,5 / 1 et booléens. Les échelles fines (1 à 10) sont
  moins reproductibles : deux juges, ou le même juge deux fois, ne s'accordent pas sur 6 contre 7. Le juge écrit
  son raisonnement *avant* ses notes, ce qui améliore la cohérence. Sa sortie est validée par Pydantic : une
  note hors échelle ou une métrique manquante donne une erreur, puis une seconde tentative avec un rappel.
- **Intervalle de confiance (bootstrap)** à côté de chaque score : 83 % sur 24 cas, c'est en réalité
  « entre 67 et 96 % ». Sans intervalle, on prend du bruit pour une amélioration.
- **Hallucination = taux** (plus bas = mieux), contrairement aux autres métriques. C'est déclaré une fois dans
  `LOWER_IS_BETTER`, et la barrière de régression (J5) en tient compte.
- **Juge Gemini « lite »** : le quota gratuit est journalier et compté par modèle ; gemini-3.5-flash était
  épuisé. C'est aussi une leçon d'observabilité : le 429 était visible dans les traces (`spans.error`).

### À toi de coder
Ajoute un contrôle exact pour les réponses « gauche » / « droite » des images de position : aujourd'hui
« à gauche du carré » contient « gauche », mais « pas à gauche, à droite » aussi. Écris d'abord un test dans
`tests/test_scoring.py` qui échoue sur ce cas, puis corrige `matches_text`, ou ajoute une règle propre aux
positions. Validation : `pytest tests/test_scoring.py`.

### Questions d'entretien
1. Quels biais connaît-on chez un LLM juge, et comment les mesurer ? (Position, longueur, auto-préférence,
   complaisance envers une référence.)
2. Pourquoi afficher un intervalle de confiance à côté d'un taux de réussite sur 24 questions ?

---

## J4 — Relecture humaine et étalonnage du juge

### Choix importants
- **On mesure le juge au lieu de lui faire confiance.** `evalab calibrate` compare chaque juge à deux
  références : la vérité exacte (gratuite, mais seulement sur les questions à réponse vérifiable) et les
  relectures humaines (rares, mais elles couvrent tout : pertinence, fidélité, hallucination). C'est la
  réponse au doute « Gemini est-il fiable ? » : on regarde son kappa, pas sa réputation.
- **Kappa de Cohen plutôt qu'accord brut.** Un juge qui répond toujours « correct » sur une campagne où
  80 % des réponses sont justes obtient 80 % d'accord… et un kappa de 0. Le test
  `test_kappa_valeurs_connues` le montre. Les faux positifs (le juge valide une réponse fausse) sont la
  complaisance ; les faux négatifs, la sévérité.
- **Tests de biais par variantes (tests métamorphiques)** : on ne sait pas toujours quelle est la bonne
  note, mais on sait comment elle doit *réagir*. Une réponse juste enrobée de flatterie doit garder sa note
  (biais de longueur) ; la réponse d'une autre question doit tomber à 0 (complaisance). Ces appels sont
  tracés à part (`kind = calibration`) et ne touchent pas aux notes de la campagne.
- **La relecture humaine porte sur un texte, pas sur une campagne.** Une même réponse rejouée depuis le
  cache dans une autre campagne retrouve sa note humaine. Elle est versionnée dans `data/reviews.jsonl`
  (`evalab labels export`), car c'est une donnée précieuse.
- **Apprentissage actif** : `evalab review` te montre d'abord les réponses où le juge et les règles ne sont
  pas d'accord, puis celles que seul le juge a notées. Dix minutes de relecture ciblée valent mieux qu'une
  heure au hasard.
- **Few-shot sans fuite** : `--fewshot N` montre au juge N exemples relus par un humain. Les cas de la
  campagne en cours en sont exclus, sinon le juge recopierait la note humaine au lieu de juger. On compare
  ensuite le kappa avec et sans exemples : c'est la seule façon de savoir si les exemples aident.

### Ce qu'a montré le premier étalonnage réel
Sur 17 questions à vérité exacte, Gemini 3.5 Flash Lite et qwen3:8b (local, gratuit) ont tous deux un accord
de 100 % (κ = 1), et résistent aux deux pièges. Ce sont des questions faciles : l'étalonnage est refait en J7
sur une campagne plus difficile. Les deux juges « contredisent » 5 fois les règles à motifs : ce sont les
cas à relire en priorité, car on ne sait pas encore qui a raison.

### À toi de coder (et de relire)
1. Lance `evalab review last -n 20` et note 20 réponses, puis `evalab labels export`. Relance
   `evalab calibrate last -j gemini:gemini-3.5-flash-lite -j ollama:qwen3:8b` : la ligne « accord avec les
   humains » se remplit.
2. Ajoute un test de **constance** : le même juge, la même réponse, interrogé 3 fois à température 0,7,
   doit rendre le même verdict. Écris la fonction dans `src/evalab/calibrate.py` et son test dans
   `tests/test_calibration.py` avec un `MockProvider` qui alterne ses réponses (le taux attendu est connu).

### Questions d'entretien
1. Un juge a 90 % d'accord avec les humains. Pourquoi ce chiffre seul ne suffit-il pas ?
2. Comment éviter qu'un LLM juge qui voit des exemples notés par un humain ne « triche » ?
