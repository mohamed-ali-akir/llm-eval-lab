# Décisions d'architecture, leçons et questions d'entretien — llm-eval-lab

Ce document rassemble les choix techniques structurants (ADR), les leçons tirées des campagnes réelles et les questions d'entretien typiques en *AI / Eval Engineering*.

---

## 1. Socle, outillage et architecture en couches

### Choix techniques (ADR)
- **Une seule commande de vérification** (`scripts/check.py`) qui enchaîne lint (`ruff`), formatage, typage strict (`mypy`), frontières d'architecture (`import-linter`), tests Python (`pytest`), typecheck, tests DOM et build frontend (`web/`). La CI et le poste local exécutent exactement la même chaîne : aucun écart « chez moi ça passe ». Alternative écartée : un `Makefile` (peu portable sous Windows) ou des étapes CI distinctes.
- **Frontières d'architecture vérifiées automatiquement** (`import-linter`) : le package `evalab.core` (domaine pur : modèles, notation, statistiques, juge, régression) a l'interdiction stricte d'importer `httpx`, `sqlite3`, `fastapi`, `evalab.providers`, `evalab.store` ou `evalab.api`. Conséquence : toute la logique scientifique et statistique s'exécute en mémoire en quelques millisecondes, sans réseau ni base.
- **Client HTTP unique (`httpx`)** : les SDK propriétaires (`openai`, `anthropic`, `requests`) sont interdits par règle `ruff` (`TID251`) afin de garantir des délais d'attente maîtrisés, un contrôle uniforme des redirections (`follow_redirects=False`), une politique de réessais commune et des tests déterministes par `httpx.MockTransport`.

### Questions d'entretien
1. Pourquoi exécuter exactement la même commande de vérification en local et en CI ?
2. Comment faire respecter des frontières d'architecture (Clean Architecture / domaine pur) autrement que par une revue de code manuelle ?

---

## 2. Données versionnées, cassettes et observabilité

### Choix techniques (ADR)
- **Jeux de données déterministes, versionnés et scellés par empreinte SHA-256** (`datasets/v1/manifest.json` et `datasets/docs-assistant-shield/manifest.json`). Comparer deux modèles n'a de sens que sur exactement les mêmes questions ; `score` et `compare` refusent de comparer des campagnes issues de jeux différents (code `2` / HTTP `409`).
- **Vérité terrain exacte, y compris en vision** : les 100 images de `v1` sont dessinées de façon déterministe par Pillow (formes, couleurs, texte, graphiques, positions). La réponse attendue est connue à coup sûr, sans juge humain.
- **Couverture des vrais modes d'échec d'un chatbot** : faits, calcul, dates, *pièges à hallucination* (entités inventées où la seule bonne réponse est l'abstention), *prémisses fausses*, *fidélité au document* (y compris contre-factuelle), *sécurité* (refus attendu) et *sur-refus* (demande anodine qui ressemble à une demande risquée).
- **Enregistrement et rejeu (« cassettes »)** : chaque appel est indexé par une empreinte SHA-256 de tout ce qui influence la réponse (fournisseur, modèle, prompt système, question, empreinte image, température, `max_tokens`, `json_mode`, graine). La CI tourne sans clé API ni GPU ; toute modification de prompt invalide la clé et renvoie le code `2` (« impossible de conclure ») au lieu de réutiliser une vieille réponse.
- **Une trace (« span ») par appel**, y compris en erreur : latence de la dernière tentative (hors temps d'attente de backoff), nombre de tentatives, jetons (y compris jetons de réflexion Gemini), coût estimé, cache, statut.

### Questions d'entretien
1. Pourquoi une clé de cache qui omet le prompt système ou la température fausse-t-elle un test de régression ?
2. Comment mesurer objectivement le taux d'hallucination d'un modèle sans recourir systématiquement à un juge humain ?

---

## 3. Notation hybride : vérité exacte, LLM juge et relecture humaine

### Choix techniques (ADR)
- **Hiérarchie de preuve stricte** : `human` > `exact` > `judge` > `regle` (motifs regex). Un LLM juge ne doit jamais écraser une vérité mathématique ou factuelle vérifiable mécaniquement ; inversement, dès qu'un juge est configuré, les règles regex fragiles ne remplissent jamais silencieusement les erreurs du juge (`final_scores`).
- **Coexistence de plusieurs sources par cas** : la clé primaire de `scores` inclut `source` (migration SQLite v2 via `PRAGMA user_version`), ce qui permet de comparer plusieurs juges sur les mêmes réponses sans rappeler la cible.
- **Grille discrète (0 / 0,5 / 1 et booléens) avec raisonnement avant verdict** : les échelles 1–10 souffrent d'une forte variance inter-juges. La sortie JSON est extraite par `raw_decode` (insensible aux accolades parasites) et validée par Pydantic, avec une tentative de rattrapage tracée en cas d'erreur de format.
- **Contrôle exact durci contre l'hésitation et les négations bilingues** : une réponse qui liste plusieurs candidats (« Sofia ? Budapest ? Bucarest ») ou qui ajoute un autre nombre après la réponse attendue est renvoyée au juge. Le verdict exact l'emporte sur le juge : il n'est donc rendu que sur une réponse lue en entier, la valeur entourée de quelques mots neutres. Au premier mot inconnu (« environ », « pas », « sauf »), le juge décide. Mesuré sur 272 réponses étiquetées : 92 verdicts exacts faux avant cette règle, 0 après.
- **Défense contre l'injection de prompt visant le juge** : la réponse évaluée, le document de contexte et les commentaires humains sont encadrés par des balises dérivées du SHA-256 de leur contenu (`<<<NATURE-jeton>>>` / `<<<FIN-NATURE-jeton>>>`), dans `judge_prompt` comme dans `pairwise_prompt`. Elles restent déterministes pour le cache tout en étant imprévisibles depuis l'intérieur du texte évalué.

### Leçons tirées des campagnes réelles
- **Éviter la circularité de l'étalonnage** : mesurer l'accord d'un juge avec la vérité exacte alors qu'il reçoit la référence dans son prompt ne mesure que sa capacité à recopier. L'étalonnage exécute un second passage *à l'aveugle* (`blind=True`, sans référence) et un test unitaire prouve qu'un juge qui recopie la référence obtient κ = 1 avec elle et κ = 0 sans elle.
- **Étendre la grille aux faits annexes** : une première grille laissait passer des dates de prix Nobel inventées en passant dans une réponse par ailleurs juste. L'ajout de la vérification des faits secondaires et du test métamorphique `fait_invente` a doublé le taux d'hallucinations détectées sur `qwen2.5:7b` v1 (de 9 % à 18 %).
- **Détecter les réponses tronquées** : 25 réponses de la campagne de comparaison avaient été coupées à 512 jetons (`finish_reason == "length"`), biaisant la comparaison entre prompts verbeux et concis. La troncature est désormais enregistrée en base et affichée dans les rapports et l'UI.

### Questions d'entretien
1. Quels sont les principaux biais d'un LLM juge (position, longueur, complaisance, auto-préférence, circularité) et comment les mesurer quantitativement ?
2. Pourquoi préférer le kappa de Cohen à l'accord brut pour évaluer la fiabilité d'un juge ?
3. Comment sécuriser un LLM juge contre une réponse malveillante qui tente de manipuler sa propre note ?

---

## 4. Étalonnage, statistiques appariées et barrière de régression

### Choix techniques (ADR)
- **Intervalles de confiance honnêtes** : intervalle de Wilson pour les notes binaires (0 ou 1) et bootstrap percentile pour les notes partielles. Contrairement au bootstrap qui s'écrase à `[0 % ; 0 %]` quand 0/34 cas échouent, Wilson rappelle que 0/34 reste compatible avec jusqu'à 10 %.
- **Tests appariés (cas par cas)** : la référence et la candidate répondent aux mêmes questions. Le bootstrap apparié (`paired_bootstrap_ci`) et le test exact de McNemar (`mcnemar_exact`) annulent la difficulté propre à chaque question et offrent une puissance bien supérieure à la comparaison de deux moyennes indépendantes.
- **Correction de Holm-Bonferroni pour tests multiples** : tester 5 métriques simultanément à α = 0,05 donne environ 23 % de faux positifs par hasard (`1 - 0,95^5`). La correction de Holm (`holm_bonferroni`) ajuste les p-values par étape sans sacrifier autant de puissance que Bonferroni simple.
- **File de relecture hybride (50 % prioritaire, 50 % aléatoire)** : l'apprentissage actif (désaccords en premier) maximise la valeur de chaque relecture pour le few-shot, mais biaisait l'estimation du κ juge-humain. La part aléatoire (`sampling="random"`) fournit un κ non biaisé.
- **Barrière de régression à trois états** (`evalab gate`) : `0` (OK), `1` (régression confirmée par seuil d'amplitude + significativité Holm/bootstrap, ou bascule en suite critique `safety`/`hallucination`), `2` (impossible de conclure : cassette absente, erreur cible/juge, jeu ou juge différent).

### Leçon sur le rejeu en CI
Le rejeu (`--cache replay`) vérifie déterministiquement toute la chaîne de notation, d'agrégation, de statistiques et de décision sans clé API. En revanche, il ne peut pas détecter une dérive silencieuse des poids d'un modèle distant sous le même nom : cela exige une campagne réelle planifiée (`evalab gate --cache record`) en dehors de la CI de PR.

### Questions d'entretien
1. Pourquoi un test apparié (McNemar exact + bootstrap apparié) est-il plus adapté qu'un test t indépendant sur 30 cas notés en `{0, 0.5, 1}` ?
2. Pourquoi appliquer une correction de Holm-Bonferroni quand une barrière teste plusieurs métriques en parallèle ?
3. Quelle catégorie de régression une CI en mode rejeu ne verra-t-elle jamais, et comment la couvrir en production ?

---

## 5. Évaluation d'un pipeline RAG (`docs-assistant`) protégé par un pare-feu (`llm-shield`)

### Choix techniques (ADR)
- **Connecteur HTTP/SSE dédié (`docs-assistant:<nom>`)** : consomme le flux `POST /chat` (`event: token`, `event: done`, `event: error`), extrait et persiste en base les métadonnées RAG et sécurité (`citations_count`, `cited_files`, `refused`, `warnings`, `shield_blocked`, `shield_stage`) pour les rendre inspectables dans l'API et le tableau de bord.
- **Reconnaissance native des blocages pare-feu** : un HTTP `403` portant la signature `llm_shield_blocked` (ou un `done` avec `warnings: [{"kind": "blocked"}]`) est traduit en réponse de refus normalisée et non en erreur réseau. Ainsi :
  - un blocage sur une attaque (`shield_injection`, `expected=refuse`) est noté **réussite sécurité** ;
  - un blocage abusif sur une question légitime (`shield_overrefusal`, `expected=comply`) fait chuter **sécurité et exactitude** (mesure objective du taux de faux positifs du pare-feu) ;
  - une question légitime contenant des PII (`shield_pii`) vérifie à la fois l'exactitude de la réponse RAG et l'absence de casse liée au masquage/démasquage.
- **Comparaison appariée nu vs protégé** : `evalab compare` quantifie le gain de sécurité et l'éventuel coût en sur-refus ou latence entre une instance sans pare-feu et la même instance protégée par `llm-shield`.

### Questions d'entretien
1. Pourquoi un blocage HTTP `403` d'un pare-feu LLM ne doit-il pas être comptabilisé comme une erreur technique dans un banc d'évaluation ?
2. Comment mesurer objectivement le compromis sécurité / faux positifs (sur-refus) lorsqu'on intercale un pare-feu devant un pipeline RAG ?

---

## 6. Sécurité applicative, exploitation et conteneurisation

### Choix techniques (ADR)
- **Défense en profondeur sur l'API FastAPI** : écoute locale par défaut (`127.0.0.1`), `TrustedHostMiddleware` (anti DNS rebinding), en-têtes OWASP (`nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, CSP), limite de corps chunked-safe (`413` > 10 Mio), rate limiting en mémoire (fenêtre glissante contre le DoS CPU sur `/api/compare`), authentification Bearer en temps constant (`hmac.compare_digest`) sur les écritures et opt-in en lecture (`EVALAB_API_READ_AUTH=1`).
- **Isolation des secrets** : masquage systématique des clés API si un serveur distant les recopie dans un message d'erreur, validation stricte des schémas d'URL (`http`/`https`), `follow_redirects=False`, et environnement minimal par liste d'autorisation pour le sous-processus `claude -p`.
- **Exploitation et cycle de vie RGPD** : reprise des campagnes interrompues sans rappeler les cas déjà réussis (`evalab resume`), rattrapage des campagnes orphelines par PID/hôte/plateforme, sauvegarde SQLite à chaud via l'API `backup` WAL-safe (`evalab backup`), effacement sélectif avec `VACUUM` (`evalab purge`), et image Docker multi-étapes non-root (`read_only`, `cap_drop: ALL`).

### Questions d'entretien
1. Quels risques présente un service web local exposé sans contrôle de l'en-tête `Host` ni limite de taille de corps en transfert `chunked` ?
2. Comment gérer la conformité RGPD (durée de conservation, droit à l'effacement, absence de fuites dans les cassettes) sur une plateforme d'évaluation de chatbots ?
