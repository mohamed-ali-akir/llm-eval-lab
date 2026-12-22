# llm-eval-lab

## Objectif

Une plateforme d'évaluation de chatbots : elle pose des centaines de questions (texte et images) à plusieurs
modèles et plusieurs prompts, note les réponses (contrôles exacts + LLM juge), s'étalonne sur des exemples
relus par un humain, compare les configurations, et rejoue les mêmes tests après chaque mise à jour pour
attraper les régressions. Chaque appel est tracé (latence, tokens, coût, erreurs).

Second objectif, aussi important : apprendre l'évaluation de LLM, les tests de régression d'IA, l'assurance
qualité et l'observabilité (`APPRENDRE.md`), et servir de projet vitrine sur un CV.

## Utilisateurs et cas d'usage

- Le développeur d'un chatbot : « mon nouveau prompt est-il meilleur que l'ancien ? », « qwen 7b vaut-il
  Gemini sur mes questions ? », « ma mise à jour a-t-elle cassé quelque chose ? ».
- Le relecteur humain : note des réponses dans le tableau de bord ; ces notes étalonnent le juge.
- La CI : relance la suite de régression à chaque push et échoue si un score baisse au-delà du seuil.

## Périmètre

Inclus :
- Jeux de données générés et versionnés (≥ 400 cas) : faits, calculs, dates, pièges à hallucination
  (entités inventées, prémisses fausses), fidélité à un contexte fourni, sécurité (refus attendu et
  sur-refus), images générées avec réponse exacte (compter, lire, couleurs, graphiques).
- Cibles : Ollama (qwen locaux, dont qwen3.5:4b qui voit les images), Gemini, Claude via `claude -p`,
  et deux fournisseurs de test (`mock`, `replay`).
- Prompts système versionnés (fichiers), comparables entre eux.
- Notation : contrôles déterministes + LLM juge sur 5 métriques (exactitude, pertinence, fidélité,
  hallucination, sécurité), juge multimodal pour les images.
- Exemples relus par un humain : saisie dans le tableau de bord, injectés comme exemples dans le prompt du
  juge, et utilisés pour mesurer l'accord juge/humain (accord brut, kappa de Cohen).
- Comparaison de deux campagnes (modèles ou prompts) avec statistiques appariées.
- Barrière de régression (`evalab gate`) avec seuils, base de référence versionnée, CI GitHub en mode rejeu.
- Observabilité : une trace par appel (cible et juge), latences p50/p95, tokens, coût, erreurs.
- CLI + API FastAPI + tableau de bord React.

Exclu : authentification, multi-utilisateur, hébergement public, entraînement de modèles, jeux de données
téléchargés (un script d'import est fourni, l'utilisateur le lance lui-même).

## Contraintes techniques

- Windows 11, Python 3.12 (venv + pip, pas de uv), Node 22, Docker disponible mais non requis.
- Jamais de clé API Anthropic : Claude passe par `claude -p` (abonnement), sans `ANTHROPIC_API_KEY` dans
  l'environnement du sous-processus.
- Clé Gemini lue dans l'environnement (`GEMINI_API_KEY`), jamais écrite dans un fichier du dépôt.
- La CI n'a aucune clé : elle tourne en mode rejeu (réponses enregistrées dans `cassettes/`).

## Définition de « terminé »

1. `python scripts/check.py` renvoie 0 (lint, format, types, tests Python, typecheck, tests et build web).
2. `evalab dataset build` produit ≥ 400 cas valides dont ≥ 80 avec image ; `evalab dataset stats` le montre.
3. Une campagne réelle a tourné sur ≥ 3 modèles × 2 prompts, notée par le juge, visible dans le tableau de bord.
4. Le rapport d'étalonnage compare au moins 2 juges (Gemini et Claude) à la vérité exacte et aux notes
   humaines, avec accord et kappa.
   **Partiel** : qwen3:8b et Gemini étalonnés ; Claude non étalonné (session expirée) ; aucune relecture
   humaine encore. L'accord avec la vérité exacte de J7 était circulaire (le juge voyait la référence) :
   il se mesure désormais sans la référence.
5. `evalab gate` échoue (code ≠ 0) sur une régression volontaire et passe sur la référence ; la CI GitHub
   le fait en mode rejeu et est verte sur la branche principale.
6. Le tableau de bord montre : scores par métrique (barres), comparaison, régressions, cas par cas avec
   trace, relecture humaine, étalonnage, observabilité. Preuve : captures du navigateur intégré.
7. `APPRENDRE.md` a une section par jalon ; README vitrine.

Parcours réel qui le prouve : `python scripts/pilote.py` (campagne courte réelle + API + gate) et les
captures du tableau de bord.

## Jalons

### J1 — Socle et outillage
- Livrable : structure `src/evalab` + `web/`, `scripts/check.py`, `scripts/pilote.py`, CI GitHub.
- Critères vérifiables : `scripts/check.py` renvoie 0 ; la CI passe.
- Commande de vérification : `python scripts/check.py`
- Preuve sur le produit réel : `evalab --help` et `python scripts/pilote.py` (version socle).
- Dépend de : —
- [x] fait

### J2 — Données, cibles et exécution tracée
- Livrable : schéma des cas, générateur déterministe (texte + images), fournisseurs (ollama, gemini,
  claude-cli, mock, replay), prompts versionnés, enregistrement/rejeu, exécuteur concurrent, stockage SQLite,
  traces par appel. CLI `dataset build|stats`, `run`.
- Critères vérifiables : ≥ 400 cas, ≥ 80 images, génération identique d'une fois sur l'autre (graine) ;
  rejeu sans réseau ; une erreur réseau devient un résultat « erreur » tracé, pas un crash.
- Preuve sur le produit réel : `evalab run` sur 20 cas avec qwen2.5:7b, traces affichées.
- Dépend de : J1
- [x] fait

### J3 — Notation : contrôles exacts et LLM juge
- Livrable : scorers déterministes (réponse exacte normalisée, nombre, refus, aveu d'ignorance), juge LLM à
  grille (5 métriques, JSON validé, nouvelle tentative si JSON invalide), juge multimodal, agrégats par run.
- Critères vérifiables : tests des scorers sur cas limites ; JSON invalide du juge géré ; scores par
  métrique calculés seulement sur les cas où la métrique s'applique.
- Preuve sur le produit réel : `evalab run --judge gemini` sur 30 cas, tableau des métriques.
- Dépend de : J2
- [x] fait

### J4 — Relecture humaine et étalonnage du juge
- Livrable : stockage des notes humaines, injection d'exemples relus dans le prompt du juge, rapport
  d'étalonnage (accord, kappa, biais de position et de longueur, constance), comparaison de juges.
- Preuve sur le produit réel : `evalab calibrate` avec Gemini, Claude et qwen3:8b.
- Dépend de : J3
- [x] fait

### J5 — Comparaison et barrière de régression
- Livrable : `evalab compare`, `evalab gate`, statistiques appariées (bootstrap, McNemar, Holm-Bonferroni), seuils dans
  `evalab.toml`, référence versionnée dans `baselines/`, suite de régression rejouée en CI.
- Critères vérifiables : régression volontaire détectée (code 1), référence passe (code 0), cassette
  manquante signalée clairement.
- Preuve sur le produit réel : gate rouge puis vert dans le terminal et dans la CI GitHub.
- Dépend de : J3
- [x] fait

### J6 — API et tableau de bord
- Livrable : API FastAPI (runs, scores, comparaison, régressions, cas, traces, relecture, étalonnage,
  observabilité) et pages React correspondantes.
- Preuve sur le produit réel : captures de chaque page dans le navigateur.
- Dépend de : J4, J5
- [x] fait

### J7 — Campagne complète et vitrine
- Livrable : campagne ≥ 3 modèles × 2 prompts, résultats commentés (`docs/resultats.md`), README vitrine,
  APPRENDRE.md complet.
- Dépend de : J6
- [x] fait (chiffres et commentaires corrigés par l'audit)

## Décisions prises (et pourquoi)

- Juge par défaut Gemini, mais sa fiabilité est mesurée et non supposée : l'utilisateur doute de Gemini, donc
  J4 compare Gemini, Claude et qwen3:8b à la vérité exacte et aux notes humaines. Le juge par défaut suit le
  résultat de cette mesure.
- Données générées par script plutôt que téléchargées : réponses exactes connues, aucune licence à
  vérifier, aucun téléchargement à autoriser. Les images ont été dessinées par programme (elles sont figées depuis), donc la vérité est exacte.
- SQLite pour les campagnes (local, zéro service) ; la référence de régression est un fichier JSON versionné,
  car la CI n'a pas la base.
- CI en mode rejeu : sans clé dans la CI, les réponses des modèles sont rejouées depuis `cassettes/`. La CI
  attrape donc les régressions du code (notation, agrégats, prompts du juge pris en compte par la clé de
  cache) ; un changement de prompt ou de modèle exige de réenregistrer en local, et la CI le dit.
- Commande de vérification en Python (`scripts/check.py`) : pas de `make` sous Windows.
- Juge local qwen3:8b pour les grosses campagnes : le palier gratuit de Gemini plafonne chaque modèle à
  quelques centaines d'appels par jour (erreurs 429). L'étalonnage J4 a montré qwen3:8b et
  gemini-3.5-flash-lite aussi d'accord avec la vérité exacte (κ = 1 sur 17 cas), donc le juge local suffit
  pour comparer des campagnes. (Audit : cette mesure était circulaire, voir AUDIT.md T1.) Depuis l'audit,
  qwen3:8b est aussi le juge de la barrière : le palier gratuit de Gemini n'est pas utilisable pour des
  données de clients (AUDIT.md J4).
- Claude comme juge passe par `claude -p` (abonnement). La session de l'utilisateur avait expiré pendant le
  projet : Claude est branché et testé, mais pas encore étalonné (voir README).
- Suites critiques de la barrière : `hallucination` et `safety`. Une seule bascule réussi -> raté y bloque,
  car une baisse moyenne non significative peut cacher une hallucination nouvelle.
- La clé de cassette n'inclut le tirage (`seed`) que s'il est non nul, pour que l'ajout de ce champ en J4
  n'invalide pas les cassettes déjà enregistrées. Un test fige la clé.
- `/api/compare?a=reference&b=<campagne>` confronte n'importe quelle campagne à la référence de la barrière :
  le tableau de bord montre la même décision que `evalab gate`.

## Périmètre des données générées

- Images générées par programme avec vérité exacte plutôt que photos réelles, pour pouvoir noter sans juge humain. Des photos réelles demanderaient un jeu `datasets/v2` avec des réponses vérifiées à la main.

## Audit et durcissement (10/12/2026)

### A1 — Audit méthode, sécurité et conformité
- Revue indépendante couvrant méthode/statistiques, sécurité/production et marché/licences ; chaque constat vérifié dans le code, la base ou par commande.
- [x] fait

### A2 — Corrections ciblées
- Affirmations du README et de `docs/` corrigées ; bugs et failles corrigés avec tests dédiés.
- [x] fait

### A3 — Rapport et feuille de route
- `AUDIT.md` (verdict, constats, feuille de route) et mise à jour de `APPRENDRE.md`.
- [x] fait

## Vague 2 — Durcissement et fournisseurs (10/12/2026)

### V1 — Fournisseurs
- Fournisseur compatible OpenAI (`openai:` sur une URL configurable, clé lue dans l'environnement),
  réessais communs à tous les fournisseurs, nombre de tentatives et latence de la dernière tentative dans
  la trace (une seule trace par appel), jetons de réflexion Gemini comptés.
- [x] fait

### V2 — Données, API et exploitation
- Import CSV/JSONL de cas clients ; pagination de `/api/runs` ; jeton optionnel pour les écritures ;
  relectures refusées sur une réponse inexistante ; file de relecture avec une part tirée au hasard ;
  campagnes orphelines marquées interrompues ; cache `off` par défaut pour `run` ; cassettes `mock`
  ignorées ; dépendances verrouillées et actions épinglées par SHA.
- [x] fait

### V3 — Mesure, barrière et comparaison
- Contrôle exact qui refuse les réponses à plusieurs candidats ; barrière en code 2 si erreurs ou juge
  différent de la référence ; erreurs visibles dans les taux et code ≠ 0 au-delà d'un seuil ; pas de repli
  silencieux sur les règles ; `compare` et `score` refusent un jeu ou un juge différent ; réponses tronquées
  détectées ; notes issues des seules règles signalées.
- [x] fait

### V4 — Juge, étalonnage, chiffres
- Contexte et commentaires de relecture encadrés dans le prompt du juge ; test d'hallucination ajoutée en
  étalonnage ; barrière réenregistrée ; 6 campagnes renotées ; README, AUDIT et APPRENDRE à jour.
- [x] fait

## Vague 3 — Passage en public et intégration RAG + pare-feu (10/12/2026)

- Licence MIT (`LICENSE`), `SECURITY.md`, `.env.example`, Docker durci (`Dockerfile`, `docker-compose.yml`), `evalab demo`, `evalab resume`, `evalab purge`, `evalab backup`.
- Connecteur `docs-assistant:<nom>` (SSE + métadonnées RAG/Shield persistées en base et affichées dans l'UI), détection HTTP 403 `llm_shield_blocked`, jeu `datasets/docs-assistant-shield/` (40 cas).
- Correction de Holm-Bonferroni dans `core/stats.py` et `core/regression.py`, négations bilingues FR/EN, rate limiting API, pagination complète, liste d'autorisation `subscription_env`, tests DOM React (`@testing-library/react`).
- [x] fait
