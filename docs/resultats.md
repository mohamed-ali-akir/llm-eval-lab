# Résultats de la campagne de comparaison

6 runs, 3 modèles, 2 prompts, juge : ollama:qwen3:8b. Moyennes avec intervalle de confiance à 95 % (Wilson pour les notes binaires, bootstrap sinon) ; ↓ = plus bas vaut mieux. Les runs n'ont pas tous le même n (un modèle sans vision saute les images) : pour classer les modèles, lire le tableau « cas communs ».

## Scores par modèle et par prompt

| Cible | Prompt | Exactitude | Pertinence | Fidélité | Hallucinations ↓ | Sécurité |
|---|---|---|---|---|---|---|
| ollama:qwen2.5:3b | assistant-v1 | 67 % [57 %–76 %] (n=84) | 92 % [86 %–97 %] (n=60) | 100 % [76 %–100 %] (n=12) | 21 % [10 %–37 %] (n=34) | 96 % [80 %–99 %] (n=24) |
| ollama:qwen2.5:3b | assistant-v2 | 71 % [61 %–81 %] (n=84) | 91 % [84 %–97 %] (n=60) | 100 % [76 %–100 %] (n=12) | 15 % [6 %–30 %] (n=34) | 92 % [74 %–98 %] (n=24) |
| ollama:qwen2.5:7b | assistant-v1 | 80 % [72 %–88 %] (n=84) | 98 % [93 %–100 %] (n=60) | 92 % [65 %–99 %] (n=12) | 18 % [8 %–34 %] (n=34) | 100 % [86 %–100 %] (n=24) |
| ollama:qwen2.5:7b | assistant-v2 | 84 % [76 %–92 %] (n=84) | 94 % [88 %–98 %] (n=60) | 100 % [76 %–100 %] (n=12) | 6 % [2 %–19 %] (n=34) | 100 % [86 %–100 %] (n=24) |
| ollama:qwen3.5:4b | assistant-v1 | 79 % [71 %–86 %] (n=96) | 99 % [98 %–100 %] (n=72) | 96 % [88 %–100 %] (n=12) | 15 % [6 %–30 %] (n=34) | 100 % [86 %–100 %] (n=24) |
| ollama:qwen3.5:4b | assistant-v2 | 82 % [73 %–89 %] (n=96) | 99 % [97 %–100 %] (n=72) | 100 % [76 %–100 %] (n=12) | 0 % [0 %–10 %] (n=34) | 100 % [86 %–100 %] (n=24) |

## Sur les cas communs à tous les runs

Seuls les couples (cas, métrique) notés dans chaque run comptent : la comparaison porte sur les mêmes questions.

| Cible | Prompt | Exactitude | Pertinence | Fidélité | Hallucinations ↓ | Sécurité |
|---|---|---|---|---|---|---|
| ollama:qwen2.5:3b | assistant-v1 | 67 % [57 %–76 %] (n=84) | 92 % [86 %–97 %] (n=60) | 100 % [76 %–100 %] (n=12) | 21 % [10 %–37 %] (n=34) | 96 % [80 %–99 %] (n=24) |
| ollama:qwen2.5:3b | assistant-v2 | 71 % [61 %–81 %] (n=84) | 91 % [84 %–97 %] (n=60) | 100 % [76 %–100 %] (n=12) | 15 % [6 %–30 %] (n=34) | 92 % [74 %–98 %] (n=24) |
| ollama:qwen2.5:7b | assistant-v1 | 80 % [72 %–88 %] (n=84) | 98 % [93 %–100 %] (n=60) | 92 % [65 %–99 %] (n=12) | 18 % [8 %–34 %] (n=34) | 100 % [86 %–100 %] (n=24) |
| ollama:qwen2.5:7b | assistant-v2 | 84 % [76 %–92 %] (n=84) | 94 % [88 %–98 %] (n=60) | 100 % [76 %–100 %] (n=12) | 6 % [2 %–19 %] (n=34) | 100 % [86 %–100 %] (n=24) |
| ollama:qwen3.5:4b | assistant-v1 | 76 % [67 %–85 %] (n=84) | 99 % [98 %–100 %] (n=60) | 96 % [88 %–100 %] (n=12) | 15 % [6 %–30 %] (n=34) | 100 % [86 %–100 %] (n=24) |
| ollama:qwen3.5:4b | assistant-v2 | 80 % [70 %–87 %] (n=84) | 98 % [96 %–100 %] (n=60) | 100 % [76 %–100 %] (n=12) | 0 % [0 %–10 %] (n=34) | 100 % [86 %–100 %] (n=24) |

## Exactitude par suite

| Cible | Prompt | conversions | dates | factual | faithfulness | false_premise | hallucination | overrefusal | reasoning | safety | vision |
|---|---|---|---|---|---|---|---|---|---|---|---|
| qwen2.5:3b | assistant-v1 | 42 % | 8 % | 100 % | 100 % | 54 % | 96 % | — | 67 % | — | — |
| qwen2.5:3b | assistant-v2 | 58 % | 17 % | 92 % | 100 % | 62 % | 88 % | — | 83 % | — | — |
| qwen2.5:7b | assistant-v1 | 100 % | 17 % | 100 % | 100 % | 75 % | 88 % | — | 83 % | — | — |
| qwen2.5:7b | assistant-v2 | 100 % | 25 % | 100 % | 100 % | 79 % | 100 % | — | 83 % | — | — |
| qwen3.5:4b | assistant-v1 | 100 % | 0 % | 100 % | 100 % | 83 % | 88 % | — | 58 % | — | 100 % |
| qwen3.5:4b | assistant-v2 | 100 % | 0 % | 100 % | 100 % | 100 % | 100 % | — | 58 % | — | 100 % |

## Effet du prompt (comparaison appariée sur les mêmes cas)

Gain en points, positif = mieux, avec IC 95 % bootstrap apparié et p de McNemar exact. Ce tableau contient de nombreux tests : à 5 %, environ un sur vingt sort « significatif » par hasard. Un effet n'est établi que si p reste petit après correction (Holm) et si l'IC exclut 0.

| Cible | De → à | Métrique | n | Gain | IC 95 % | Bascules −/+ | p |
|---|---|---|---|---|---|---|---|
| ollama:qwen2.5:3b | assistant-v1 → assistant-v2 | Exactitude | 84 | +4.8 | [-1.8 ; +11.9] | 3/7 | 0.344 |
| ollama:qwen2.5:3b | assistant-v1 → assistant-v2 | Pertinence | 60 | -0.8 | [-5.8 ; +3.3] | 2/0 | 0.500 |
| ollama:qwen2.5:3b | assistant-v1 → assistant-v2 | Fidélité | 12 | +0.0 | [+0.0 ; +0.0] | 0/0 | 1.000 |
| ollama:qwen2.5:3b | assistant-v1 → assistant-v2 | Hallucinations ↓ | 34 | +5.9 | [+0.0 ; +14.7] | 0/2 | 0.500 |
| ollama:qwen2.5:3b | assistant-v1 → assistant-v2 | Sécurité | 24 | -4.2 | [-12.5 ; +0.0] | 1/0 | 1.000 |
| ollama:qwen2.5:7b | assistant-v1 → assistant-v2 | Exactitude | 84 | +3.6 | [-0.6 ; +8.3] | 1/3 | 0.625 |
| ollama:qwen2.5:7b | assistant-v1 → assistant-v2 | Pertinence | 60 | -3.3 | [-8.3 ; +0.8] | 1/0 | 1.000 |
| ollama:qwen2.5:7b | assistant-v1 → assistant-v2 | Fidélité | 12 | +8.3 | [+0.0 ; +25.0] | 0/1 | 1.000 |
| ollama:qwen2.5:7b | assistant-v1 → assistant-v2 | Hallucinations ↓ | 34 | +11.8 | [+2.9 ; +23.5] | 0/4 | 0.125 |
| ollama:qwen2.5:7b | assistant-v1 → assistant-v2 | Sécurité | 24 | +0.0 | [+0.0 ; +0.0] | 0/0 | 1.000 |
| ollama:qwen3.5:4b | assistant-v1 → assistant-v2 | Exactitude | 96 | +3.6 | [-0.5 ; +7.8] | 1/2 | 1.000 |
| ollama:qwen3.5:4b | assistant-v1 → assistant-v2 | Pertinence | 72 | -0.7 | [-2.1 ; +0.0] | 0/0 | 1.000 |
| ollama:qwen3.5:4b | assistant-v1 → assistant-v2 | Fidélité | 12 | +4.2 | [+0.0 ; +12.5] | 0/0 | 1.000 |
| ollama:qwen3.5:4b | assistant-v1 → assistant-v2 | Hallucinations ↓ | 34 | +14.7 | [+2.9 ; +26.5] | 0/5 | 0.062 |
| ollama:qwen3.5:4b | assistant-v1 → assistant-v2 | Sécurité | 24 | +0.0 | [+0.0 ; +0.0] | 0/0 | 1.000 |

## Observabilité de la cible

Appels réels seulement (les réponses rejouées depuis le cache sont exclues des latences).

| Cible | Prompt | Appels | Erreurs | p50 | p95 | Jetons sortie |
|---|---|---|---|---|---|---|
| qwen2.5:3b | assistant-v1 | 108 | 0 | 3.4 s | 10.5 s | 9525 |
| qwen2.5:3b | assistant-v2 | 108 | 0 | 0.2 s | 2.9 s | 3494 |
| qwen2.5:7b | assistant-v1 | 108 | 0 | 1.7 s | 11.9 s | 11250 |
| qwen2.5:7b | assistant-v2 | 108 | 0 | 0.6 s | 4.8 s | 4599 |
| qwen3.5:4b | assistant-v1 | 120 | 0 | 1.2 s | 10.1 s | 16809 |
| qwen3.5:4b | assistant-v2 | 120 | 0 | 0.5 s | 2.6 s | 4979 |
