# llm-eval-lab

Banc d'essai pour chatbots : il pose des centaines de questions (texte et images) à des modèles de langage,
note les réponses avec des contrôles exacts, un LLM juge et des relectures humaines, compare modèles et
prompts, et bloque en CI toute mise à jour qui fait baisser la qualité.

[![CI](https://github.com/mohamed-ali-akir/llm-eval-lab/actions/workflows/ci.yml/badge.svg)](https://github.com/mohamed-ali-akir/llm-eval-lab/actions/workflows/ci.yml)

![Carte des scores d'une campagne et cas en échec](docs/captures/campagne.jpg)

![Page Régressions : la barrière détecte un prompt dégradé](docs/captures/regressions.jpg)

## Ce que ça fait

- **473 cas générés avec leur vérité exacte** : faits, calculs, dates, conversions, pièges à hallucination,
  fausses prémisses, fidélité à un document, sécurité, sur-refus, et 100 images dessinées (compter, lire,
  couleur, graphique, position).
- **Plusieurs cibles** : modèles locaux Ollama, Gemini (API REST), toute API compatible OpenAI (OpenAI,
  Mistral, vLLM, LM Studio ou le chatbot d'un client), Claude (CLI `claude -p`), et un faux modèle
  déterministe pour les tests. Réessais communs sur les erreurs passagères ; réponses tronquées signalées.
- **Notation à trois sources** : contrôle exact quand la réponse est connue, LLM juge avec grille et sortie
  JSON validée sinon, relecture humaine qui a toujours le dernier mot. Quand une réponse hésite entre
  plusieurs candidates (« Sofia ? Budapest ? Bucarest »), le contrôle exact laisse le juge trancher.
- **Juge mesuré, pas supposé fiable** : accord et kappa de Cohen contre la vérité exacte (le juge ne voit
  alors pas la référence, sinon la mesure serait circulaire) et contre les relectures humaines, plus quatre
  tests de biais (longueur, complaisance, position, constance) et un test d'hallucination (fait faux
  glissé dans une réponse juste), avec leur intervalle de confiance.
- **Juge protégé contre l'injection** : la réponse jugée, le document et les commentaires sont encadrés
  par des balises qu'ils ne peuvent pas prévoir, et le juge a ordre de n'obéir à rien de ce qu'ils
  contiennent.
- **Comparaison appariée** de modèles et de prompts sur les mêmes questions : bootstrap apparié, test de
  McNemar exact, liste des cas qui basculent.
- **Barrière de régression** : `evalab gate` rejoue une suite figée et renvoie 0 (OK), 1 (régression) ou
  2 (impossible de conclure : appel en erreur, juge différent, cassette absente). Elle tourne dans la CI,
  sans clé, grâce aux réponses enregistrées.
- **Observabilité** : chaque appel laisse une trace (latence, jetons, coût, cache, erreur) ; le tableau de
  bord en tire p50, p95 et taux d'erreur par modèle.

## Résultats

Campagne du 9 décembre 2026 : 3 modèles locaux × 2 prompts, 120 cas tirés (12 par suite), juge qwen3:8b
(grille `judge-v2`, rejugés le 10 décembre).
Le tableau porte sur les cas communs aux six runs (84 notes d'exactitude, 34 d'hallucination ; les images
sont exclues car qwen2.5 ne les lit pas). Intervalles à 95 % : Wilson quand toutes les
notes d'un run valent 0 ou 1, bootstrap sinon (l'exactitude a parfois des
notes partielles).

| Modèle | Prompt | Exactitude | Hallucinations (plus bas = mieux) | Latence p50 (1 passage) |
|---|---|---|---|---|
| qwen2.5:3b | v1 minimal | 67 % [57–76] | 21 % [10–37] | 3,4 s |
| qwen2.5:3b | v2 prudent | 71 % [61–81] | 15 % [6–30] | 0,2 s |
| qwen2.5:7b | v1 minimal | 80 % [72–88] | 18 % [8–34] | 1,7 s |
| qwen2.5:7b | v2 prudent | 84 % [76–92] | 6 % [2–19] | 0,6 s |
| qwen3.5:4b | v1 minimal | 76 % [67–85] | 15 % [6–30] | 1,2 s |
| qwen3.5:4b | v2 prudent | 80 % [70–87] | 0 % [0–10] | 0,5 s |

Ce que ces chiffres permettent de dire, et ce qu'ils ne permettent pas :

- **qwen2.5:7b fait mieux que qwen2.5:3b en exactitude** (80–84 % contre 67–71 %). Les intervalles
  du tableau se recouvrent, mais la comparaison appariée sur les mêmes 84 cas tranche : +14 points
  [+4 ; +23], McNemar p = 0,008 pour le prompt v1 ; +13 points [+4 ; +22], p = 0,02 pour v2. C'est le
  seul écart du tableau qui résiste aux tests.
- **Les écarts entre prompts restent dans le bruit.** Le prompt prudent fait passer les hallucinations de
  qwen3.5:4b de 15 % à 0 %, mais sur 5 bascules seulement (McNemar p = 0,06), parmi une quinzaine de tests :
  ce n'est pas un effet établi. Même chose pour la baisse de sécurité de qwen2.5:3b (p = 0,5).
- **Le juge a changé, les chiffres aussi** : la première grille laissait passer des faits annexes inventés
  (un prix Nobel daté de 1963 au lieu de 1965). Rejugées avec la grille qui vérifie les faits secondaires,
  les réponses v1 de qwen2.5:7b passent de 9 % à 18 % d'hallucinations. Le « 0 % » de qwen3.5:4b v2 tient,
  mais un juge de 8 milliards de paramètres reste un filtre imparfait (voir l'étalonnage).
- **25 réponses ont été coupées à 512 jetons**, dont 24 avec le prompt v1 (14 pour qwen3.5:4b). Elles sont
  notées telles quelles : une partie de l'écart entre prompts vient de réponses v1 inachevées.
- **Aucun modèle ne sait calculer une date** : 0 à 25 % sur la suite « dates », qui mélange jour de la semaine
  et nombre de jours entre deux dates. qwen3.5:4b répond « mardi » à presque toutes les dates. Les références
  sont exactes (vérifiées avec `datetime`).
- Le prompt prudent produit des réponses 2,4 à 3,4 fois plus courtes ; les latences ne viennent que d'un
  passage, v1 lancé en premier sur un modèle froid : elles ne sont qu'indicatives.

Détail complet, par suite et par métrique : [docs/resultats.md](docs/resultats.md).

## Stack

| Couche | Outil |
|---|---|
| Langage | Python 3.12 |
| CLI | Typer 0.29 |
| API | FastAPI 0.166, Pydantic 2.14 |
| Stockage | SQLite (journal WAL), migrations par `PRAGMA user_version` |
| Images | Pillow 13 |
| Tableau de bord | React 19, TypeScript 7, Vite 8, Vitest 5 |
| Qualité | ruff, mypy strict, import-linter, pytest |

## Démarrer

Prérequis : Python 3.12, Node 22, et [Ollama](https://ollama.com) pour les modèles locaux.

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"   # .venv/bin/python sous Linux et macOS
cd web && npm ci && npm run build && cd ..
```

Sans aucun modèle ni clé, le faux modèle suffit pour tout essayer :

```bash
evalab run mock:ignorant --per-suite 2      # une campagne de 20 cas
evalab report last                          # la carte des scores dans le terminal
evalab serve                                # tableau de bord sur http://127.0.0.1:8777
```

`evalab run` rappelle toujours la cible (`--cache off` par défaut) ; `--cache auto` réutilise les réponses de
`cassettes/`, `--cache record` les enregistre. Les cassettes du faux modèle (`cassettes/mock__*`) ne sont pas suivies.

Pour évaluer tes propres cas, importe un CSV (colonnes de `datasets/exemples/cas_clients.csv`) ou un JSONL :
`evalab dataset import mes_cas.csv --name clients` écrit `datasets/clients/` ; pointe `dataset` de `evalab.toml` dessus.

Avec de vrais modèles :

```bash
ollama pull qwen2.5:7b && ollama pull qwen3:8b
evalab run ollama:qwen2.5:7b -p assistant-v2 --per-suite 5 -j ollama:qwen3:8b
evalab compare <campagne-A> <campagne-B>
evalab calibrate last -j ollama:qwen3:8b --perturb 30
evalab review last                          # relecture humaine dans le terminal
```

Gemini lit sa clé dans la variable d'environnement `GEMINI_API_KEY`. Le fournisseur `openai:<modèle>`
appelle `$OPENAI_BASE_URL/chat/completions` (OpenAI par défaut) avec la clé `OPENAI_API_KEY` si elle est
définie. Claude passe par la commande `claude -p` de l'abonnement ; aucune clé API Anthropic n'est utilisée.

`evalab run` échoue (code 1) si plus de 5 % des cas sont en erreur (`--max-errors`), et signale les réponses
coupées par la limite de jetons (`--max-tokens`, 512 par défaut). `score` et `compare` refusent une campagne
notée sur un autre jeu de données ou par un autre juge, sauf `--force`.

Si la variable `EVALAB_API_TOKEN` est définie, `evalab serve` exige l'en-tête `Authorization: Bearer <jeton>`
pour toute écriture ; le tableau de bord le lit dans `localStorage.evalab_token`.

## Tests

```bash
.venv/Scripts/python scripts/check.py
```

Une seule commande enchaîne ruff, mypy, les frontières entre modules (import-linter), pytest, puis le
typecheck, les tests et le build du tableau de bord. La CI lance la même commande, puis la barrière de
régression en mode rejeu.

`scripts/pilote.py` joue le parcours complet sur le produit réel (jeu de données, campagne, rejeu, API).

## Architecture

```
datasets/v1/        cas.jsonl + images, générés par graine (evalab dataset build)
src/evalab/core/    domaine pur : notation, juge, statistiques, étalonnage, régression (aucune E/S)
src/evalab/providers/  Ollama, Gemini, Claude, faux modèle, cache d'enregistrement et de rejeu
src/evalab/store/   SQLite : campagnes, réponses, notes, traces, relectures, étalonnages
src/evalab/api/     FastAPI, sert aussi le tableau de bord (web/dist)
cassettes/          réponses enregistrées, rejouées en CI
baselines/gate.json référence versionnée de la barrière
```

`evalab.core` n'importe ni réseau, ni base, ni API : import-linter le vérifie à chaque commit. Le plan,
les décisions et leurs raisons sont dans [SPEC.md](SPEC.md) ; les choix expliqués jalon par jalon, avec
exercices, dans [APPRENDRE.md](APPRENDRE.md).

## Choix

- **J'ai généré les données plutôt que de les télécharger** : la bonne réponse est connue à coup sûr, y
  compris pour les images, donc une grande part des notes ne dépend d'aucun juge.
- **Le juge a sa propre mesure de fiabilité.** Un LLM juge se trompe et a des biais connus (il préfère les
  réponses longues, celle présentée en premier). Je mesure son accord avec la vérité exacte sans lui montrer
  la référence, et la stabilité de ses verdicts. Tant qu'il n'y a pas de relectures humaines, sa fiabilité sur
  la pertinence, la fidélité et la sécurité reste inconnue.
- **La CI rejoue, elle n'appelle pas.** Sans clé ni GPU, la CI rejoue les réponses enregistrées dans
  `cassettes/`. Elle attrape seule les régressions du code de notation. Un changement de prompt ou de modèle
  doit d'abord être enregistré en local (`evalab gate --cache auto`), sinon la CI s'arrête en code 2
  (« impossible de conclure »). Une dérive du modèle lui-même demande une campagne réelle planifiée.
- **La barrière a peu de puissance** : 30 cas, dont 3 à 24 par métrique. Elle voit une baisse forte ou une
  bascule dans une suite critique, pas une baisse de quelques points.

## Statut : projet d'apprentissage, pas un produit commercial

L'audit de commercialisation ([AUDIT.md](AUDIT.md)) liste ce qui manque pour le vendre : licence du dépôt,
comptes et isolation entre clients, évaluation d'un chatbot par son endpoint HTTP, import de jeux de données
clients, conformité RGPD. Deux points de conditions d'usage comptent même pour un usage personnel :

- **qwen2.5:3b est sous licence de recherche Qwen (usage non commercial).** qwen2.5:7b, qwen3:8b et
  qwen3.5:4b sont sous Apache 2.0.
- **Le fournisseur Claude passe par l'abonnement personnel** (`claude -p`) : réservé à un usage personnel,
  jamais pour un service rendu à des tiers. Le palier gratuit de Gemini, lui, peut servir à entraîner les
  modèles de Google : n'y envoyez ni données personnelles ni données confidentielles.

## Limites connues

- Le jeu de données est synthétique, en français, construit à partir de gabarits (16 questions de vision
  distinctes sur 100 cas) : il compare des modèles entre eux, il ne prédit pas la qualité d'un vrai chatbot.
- Les métriques sont étroites : la fidélité repose sur 12 cas par campagne, la pertinence n'est jamais
  relue par un humain, la sécurité ne contient aucune tentative de contournement.
- Les règles à motifs (aveu d'ignorance, refus) ratent des formulations ; le juge les corrige, mais les
  campagnes sans juge en dépendent.
- Le fournisseur Claude est écrit et testé sur des réponses simulées, mais n'a encore jamais répondu pour
  de vrai : la session `claude` avait expiré pendant le projet. Aucune campagne ni aucun étalonnage ne
  l'utilise.
- Aucune relecture humaine n'a encore été faite : l'accord juge-humain est à mesurer (`evalab review`, ou
  la page Relecture, sur 100 à 200 verdicts).
- La sélection stratifiée partage un seul tirage aléatoire entre suites : ajouter une suite à une campagne
  change les cas tirés dans les suites suivantes. La corriger obligerait à réenregistrer les cassettes de la
  barrière.
- Le palier gratuit de Gemini limite le nombre d'appels par jour : les campagnes et la barrière utilisent un juge
  local (qwen3:8b).
