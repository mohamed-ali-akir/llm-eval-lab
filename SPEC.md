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
- Commits avec l'identité noreply GitHub de l'utilisateur, sans trace d'IA.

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
- Livrable : structure `src/evalab` + `web/`, `scripts/check.py`, `scripts/pilote.py`, hooks Claude, agent
  relecteur, CLAUDE.md, CI GitHub, dépôt privé.
- Critères vérifiables : check renvoie 0 ; un test cassé exprès fait renvoyer 2 au Stop hook ; la CI passe.
- Commande de vérification : `python scripts/check.py`
- Preuve sur le produit réel : `evalab --help` et `python scripts/pilote.py` (version socle).
- Dépend de : —
- Effort conseillé : medium
- [x] fait

### J2 — Données, cibles et exécution tracée
- Livrable : schéma des cas, générateur déterministe (texte + images), fournisseurs (ollama, gemini,
  claude-cli, mock, replay), prompts versionnés, enregistrement/rejeu, exécuteur concurrent, stockage SQLite,
  traces par appel. CLI `dataset build|stats`, `run`.
- Critères vérifiables : ≥ 400 cas, ≥ 80 images, génération identique d'une fois sur l'autre (graine) ;
  rejeu sans réseau ; une erreur réseau devient un résultat « erreur » tracé, pas un crash.
- Preuve sur le produit réel : `evalab run` sur 20 cas avec qwen2.5:3b, traces affichées.
- Dépend de : J1
- Effort conseillé : high (schéma de données)
- [x] fait

### J3 — Notation : contrôles exacts et LLM juge
- Livrable : scorers déterministes (réponse exacte normalisée, nombre, refus, aveu d'ignorance), juge LLM à
  grille (5 métriques, JSON validé, nouvelle tentative si JSON invalide), juge multimodal, agrégats par run.
- Critères vérifiables : tests des scorers sur cas limites ; JSON invalide du juge géré ; scores par
  métrique calculés seulement sur les cas où la métrique s'applique.
- Preuve sur le produit réel : `evalab run --judge gemini` sur 30 cas, tableau des métriques.
- Dépend de : J2
- Effort conseillé : medium
- [x] fait

### J4 — Relecture humaine et étalonnage du juge
- Livrable : stockage des notes humaines, injection d'exemples relus dans le prompt du juge, rapport
  d'étalonnage (accord, kappa, biais de position et de longueur, constance), comparaison de juges.
- Preuve sur le produit réel : `evalab calibrate` avec Gemini, Claude et qwen3:8b.
- Dépend de : J3
- Parallélisable avec : J5 (fichiers distincts : `calibration.py` vs `regression.py`)
- Effort conseillé : medium
- [x] fait

### J5 — Comparaison et barrière de régression
- Livrable : `evalab compare`, `evalab gate`, statistiques appariées (bootstrap, McNemar), seuils dans
  `evalab.toml`, référence versionnée dans `baselines/`, suite de régression rejouée en CI.
- Critères vérifiables : régression volontaire détectée (code 1), référence passe (code 0), cassette
  manquante signalée clairement.
- Preuve sur le produit réel : gate rouge puis vert dans le terminal et dans la CI GitHub.
- Dépend de : J3
- Parallélisable avec : J4
- Effort conseillé : high (statistiques et CI)
- [x] fait

### J6 — API et tableau de bord
- Livrable : API FastAPI (runs, scores, comparaison, régressions, cas, traces, relecture, étalonnage,
  observabilité) et pages React correspondantes.
- Preuve sur le produit réel : captures de chaque page dans le navigateur intégré.
- Dépend de : J4, J5
- Effort conseillé : medium
- [x] fait

### J7 — Campagne complète et vitrine
- Livrable : campagne ≥ 3 modèles × 2 prompts, résultats commentés (`docs/resultats.md`), README vitrine,
  APPRENDRE.md complet.
- Dépend de : J6
- Effort conseillé : medium
- [x] fait (chiffres et commentaires corrigés par l'audit)

## Décisions prises (et pourquoi)

- Juge par défaut Gemini, mais sa fiabilité est mesurée et non supposée : l'utilisateur doute de Gemini, donc
  J4 compare Gemini, Claude et qwen3:8b à la vérité exacte et aux notes humaines. Le juge par défaut suit le
  résultat de cette mesure.
- Données générées par script plutôt que téléchargées : réponses exactes connues, aucune licence à
  vérifier, aucun téléchargement à autoriser. Les images sont dessinées par Pillow, donc la vérité est exacte.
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

## Écarts avec le prompt d'origine (et pourquoi)

- « AI constructions platform » compris comme plateforme d'évaluation de chatbots.
- « Évaluer ce qu'il y a dans la photo » : images générées avec vérité exacte plutôt que photos réelles, pour
  pouvoir noter sans juge humain. Des photos réelles demanderaient un jeu `datasets/v2` avec des réponses
  vérifiées à la main (non fait).

## Audit commercial (10/12/2026)

Demande : « l'app est-elle prête à être commercialisée ? Sinon, relever toutes les limites et tous les points
fallacieux, et comment les régler ». Réponses de cadrage : llm-eval-lab ; comparer trois formes de vente (SaaS
hébergé, logiciel auto-hébergé, outil de consultant) ; audit puis corrections ciblées ; relecteurs en
parallèle, commits locaux, poussée et PR autorisées, mode apprentissage.

Condition de sortie : `AUDIT.md` liste chaque limite vérifiée (preuve, gravité, forme de vente touchée,
correction) avec un verdict par forme de vente ; les points fallacieux, bugs et failles corrigeables sans
nouvelle architecture sont corrigés avec un test ; `scripts/check.py` renvoie 0 ; une PR est ouverte.

### A1 — Audit indépendant
- Trois relecteurs au contexte neuf : méthode et affirmations, sécurité et production, marché et licences.
- Chaque constat revérifié par l'auteur avant d'entrer dans `AUDIT.md` ; les constats non confirmés sont
  écartés et notés comme tels.
- [x] fait

### A2 — Corrections ciblées
- Affirmations trompeuses du README et de docs/ corrigées ; bugs et failles corrigés avec un test chacun.
- Hors périmètre : comptes, multi-clients, facturation (feuille de route).
- [x] fait

### A3 — Rapport, feuille de route et clôture
- `AUDIT.md` (verdict, constats, feuille de route chiffrée par forme de vente), section APPRENDRE.md, PR.
- [x] fait

## Vague 2 — corrections de l'analyse (10/12/2026)

Demande : « corrige tout ce que tu peux toi-même », après une analyse par un agent neuf qui a relevé 31
limites et ajouts notés en urgence. Les autorisations de l'audit restent valables (commits locaux, branche
poussée et PR, relecteurs en parallèle, mode apprentissage) ; pas de nouvel entretien.

Condition de sortie : chaque point corrigeable sans décision de l'utilisateur est corrigé avec un test qui
échoue sans la correction ; les 6 campagnes du README sont renotées avec la grille actuelle et les chiffres
régénérés ; la barrière est réenregistrée ; `scripts/check.py` renvoie 0 ; une PR est ouverte.

### V1 — Fournisseurs (agent, worktree)
- Fournisseur compatible OpenAI (`openai:` sur une URL configurable, clé lue dans l'environnement),
  réessais communs à tous les fournisseurs, nombre de tentatives et latence de la dernière tentative dans
  la trace (une seule trace par appel), jetons de réflexion Gemini comptés.
- [x] fait

### V2 — Données, API et exploitation (agent, worktree)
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

Hors périmètre, décisions de l'utilisateur : licence et visibilité du dépôt, relectures humaines.
Reportés (gros chantiers) : conversations à plusieurs tours, suite de contournements (change l'empreinte du
jeu et invalide les campagnes), répétitions `--repeat`, rapport HTML, démo publique.
