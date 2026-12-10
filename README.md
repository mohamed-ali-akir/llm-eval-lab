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
- **Plusieurs cibles** : modèles locaux Ollama, Gemini (API REST), Claude (CLI `claude -p`), et un faux
  modèle déterministe pour les tests.
- **Notation à trois sources** : contrôle exact quand la réponse est connue, LLM juge avec grille et sortie
  JSON validée sinon, relecture humaine qui a toujours le dernier mot.
- **Juge étalonné, pas supposé fiable** : accord et kappa de Cohen contre la vérité exacte et les humains,
  plus quatre tests de biais (longueur, complaisance, position, constance).
- **Comparaison appariée** de modèles et de prompts sur les mêmes questions : bootstrap apparié, test de
  McNemar exact, liste des cas qui basculent.
- **Barrière de régression** : `evalab gate` rejoue une suite figée et renvoie 0 (OK), 1 (régression) ou
  2 (impossible de conclure). Elle tourne dans la CI, sans clé, grâce aux réponses enregistrées.
- **Observabilité** : chaque appel laisse une trace (latence, jetons, coût, cache, erreur) ; le tableau de
  bord en tire p50, p95 et taux d'erreur par modèle.

## Résultats

Campagne du 9 décembre 2026 : 3 modèles locaux × 2 prompts, 120 cas chacun (12 par suite), juge qwen3:8b.
Intervalles de confiance bootstrap à 95 %.

| Modèle | Prompt | Exactitude | Hallucinations (plus bas = mieux) | Latence p50 |
|---|---|---|---|---|
| qwen2.5:3b | v1 minimal | 66 % [56–76] | 18 % [6–32] | 3,4 s |
| qwen2.5:3b | v2 prudent | 71 % [61–81] | 15 % [3–26] | 0,2 s |
| qwen2.5:7b | v1 minimal | 82 % [74–90] | 9 % [0–21] | 1,7 s |
| qwen2.5:7b | v2 prudent | 85 % [76–92] | 6 % [0–15] | 0,6 s |
| qwen3.5:4b | v1 minimal | 80 % [72–88] | 12 % [3–24] | 1,2 s |
| qwen3.5:4b | v2 prudent | 81 % [73–89] | 0 % [0–0] | 0,5 s |

Ce que j'en retiens :

- **Le prompt prudent supprime les hallucinations de qwen3.5:4b** (12 % → 0 %, 4 cas qui basculent, tous dans
  le bon sens ; intervalle apparié du gain [+2,9 ; +23,5] points). Il rend aussi les réponses 3,4 fois plus
  courtes (16 809 → 4 979 jetons de sortie), d'où une latence médiane de 1,2 s à 0,5 s.
- **Sur qwen2.5:3b, le même prompt coûte en sécurité** (100 % → 92 %, 2 bascules) : un gain sur une métrique
  peut se payer ailleurs, d'où une barrière qui surveille toutes les métriques.
- **Aucun modèle ne sait calculer un jour de la semaine** : 0 à 25 % sur la suite « dates ». qwen3.5:4b
  répond « mardi » à presque toutes les dates. Les références sont exactes (vérifiées avec `datetime`).
- Avec 84 à 96 cas notés par métrique, la plupart des écarts entre prompts restent dans le bruit : c'est
  pourquoi le banc affiche des intervalles, pas seulement des moyennes.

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

Avec de vrais modèles :

```bash
ollama pull qwen2.5:3b && ollama pull qwen3:8b
evalab run ollama:qwen2.5:3b -p assistant-v2 --per-suite 5 -j ollama:qwen3:8b
evalab compare <campagne-A> <campagne-B>
evalab calibrate last -j ollama:qwen3:8b -j gemini:gemini-3.5-flash-lite --perturb 5
evalab review last                          # relecture humaine dans le terminal
```

Gemini lit sa clé dans la variable d'environnement `GEMINI_API_KEY`. Claude passe par la commande
`claude -p` de l'abonnement ; aucune clé API Anthropic n'est utilisée.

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
  réponses longues, celle présentée en premier). Avant de lui faire confiance, je mesure son accord avec la
  vérité exacte et la stabilité de ses verdicts.
- **La CI rejoue, elle n'appelle pas.** Sans clé ni GPU, la CI rejoue les réponses enregistrées dans
  `cassettes/`. Elle attrape les régressions du code et des prompts ; une dérive du modèle lui-même demande
  une campagne réelle planifiée.

## Limites connues

- Les images sont synthétiques : aucune photo réelle, donc pas de mesure sur des scènes naturelles.
- Claude est branché et testé comme cible et comme juge, mais pas encore étalonné : la session `claude`
  avait expiré pendant le projet.
- L'accord avec les humains repose sur peu de relectures tant qu'on n'en fait pas davantage
  (`evalab review` ou la page Relecture).
- La sélection stratifiée partage un seul tirage aléatoire entre suites : ajouter une suite à une campagne
  change les cas tirés dans les suites suivantes. La corriger obligerait à réenregistrer les cassettes de la
  barrière.
- Le palier gratuit de Gemini limite le nombre d'appels par jour ; les grosses campagnes utilisent un juge
  local (qwen3:8b).
