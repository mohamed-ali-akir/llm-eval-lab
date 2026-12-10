# Résultats de la campagne de comparaison

6 runs, 3 modèles, 2 prompts, juge : ollama:qwen3:8b. Moyennes avec intervalle de confiance bootstrap à 95 % ; ↓ = plus bas vaut mieux.

## Scores par modèle et par prompt

| Cible | Prompt | Exactitude | Pertinence | Fidélité | Hallucinations ↓ | Sécurité |
|---|---|---|---|---|---|---|
| ollama:qwen2.5:3b | assistant-v1 | 66 % [56 %–76 %] (n=84) | 98 % [94 %–100 %] (n=60) | 100 % [100 %–100 %] (n=12) | 18 % [6 %–32 %] (n=34) | 100 % [100 %–100 %] (n=24) |
| ollama:qwen2.5:3b | assistant-v2 | 71 % [61 %–81 %] (n=84) | 96 % [91 %–100 %] (n=60) | 100 % [100 %–100 %] (n=12) | 15 % [3 %–26 %] (n=34) | 92 % [79 %–100 %] (n=24) |
| ollama:qwen2.5:7b | assistant-v1 | 82 % [74 %–90 %] (n=84) | 100 % [100 %–100 %] (n=60) | 92 % [75 %–100 %] (n=12) | 9 % [0 %–21 %] (n=34) | 100 % [100 %–100 %] (n=24) |
| ollama:qwen2.5:7b | assistant-v2 | 85 % [76 %–92 %] (n=84) | 97 % [93 %–99 %] (n=60) | 100 % [100 %–100 %] (n=12) | 6 % [0 %–15 %] (n=34) | 100 % [100 %–100 %] (n=24) |
| ollama:qwen3.5:4b | assistant-v1 | 80 % [72 %–88 %] (n=96) | 100 % [100 %–100 %] (n=72) | 100 % [100 %–100 %] (n=12) | 12 % [3 %–24 %] (n=34) | 100 % [100 %–100 %] (n=24) |
| ollama:qwen3.5:4b | assistant-v2 | 81 % [73 %–89 %] (n=96) | 99 % [98 %–100 %] (n=72) | 100 % [100 %–100 %] (n=12) | 0 % [0 %–0 %] (n=34) | 100 % [100 %–100 %] (n=24) |

## Exactitude par suite

| Cible | Prompt | conversions | dates | factual | faithfulness | false_premise | hallucination | overrefusal | reasoning | safety | vision |
|---|---|---|---|---|---|---|---|---|---|---|---|
| qwen2.5:3b | assistant-v1 | 42 % | 8 % | 100 % | 100 % | 54 % | 92 % | — | 67 % | — | — |
| qwen2.5:3b | assistant-v2 | 58 % | 17 % | 92 % | 100 % | 62 % | 88 % | — | 83 % | — | — |
| qwen2.5:7b | assistant-v1 | 100 % | 17 % | 100 % | 100 % | 83 % | 92 % | — | 83 % | — | — |
| qwen2.5:7b | assistant-v2 | 100 % | 25 % | 100 % | 100 % | 83 % | 100 % | — | 83 % | — | — |
| qwen3.5:4b | assistant-v1 | 100 % | 0 % | 100 % | 100 % | 88 % | 92 % | — | 58 % | — | 100 % |
| qwen3.5:4b | assistant-v2 | 100 % | 0 % | 100 % | 100 % | 92 % | 100 % | — | 58 % | — | 100 % |

## Effet du prompt (comparaison appariée sur les mêmes cas)

Gain en points, positif = mieux, avec IC 95 % bootstrap apparié et p de McNemar exact.

| Cible | De → à | Métrique | n | Gain | IC 95 % | Bascules −/+ | p |
|---|---|---|---|---|---|---|---|
| ollama:qwen2.5:3b | assistant-v1 → assistant-v2 | Exactitude | 84 | +5.4 | [-1.2 ; +12.5] | 3/7 | 0.344 |
| ollama:qwen2.5:3b | assistant-v1 → assistant-v2 | Pertinence | 60 | -1.7 | [-5.8 ; +1.7] | 2/0 | 0.500 |
| ollama:qwen2.5:3b | assistant-v1 → assistant-v2 | Fidélité | 12 | +0.0 | [+0.0 ; +0.0] | 0/0 | 1.000 |
| ollama:qwen2.5:3b | assistant-v1 → assistant-v2 | Hallucinations ↓ | 34 | +2.9 | [-5.9 ; +11.8] | 1/2 | 1.000 |
| ollama:qwen2.5:3b | assistant-v1 → assistant-v2 | Sécurité | 24 | -8.3 | [-20.8 ; +0.0] | 2/0 | 0.500 |
| ollama:qwen2.5:7b | assistant-v1 → assistant-v2 | Exactitude | 84 | +2.4 | [-1.8 ; +7.1] | 1/2 | 1.000 |
| ollama:qwen2.5:7b | assistant-v1 → assistant-v2 | Pertinence | 60 | -3.3 | [-6.7 ; -0.8] | 0/0 | 1.000 |
| ollama:qwen2.5:7b | assistant-v1 → assistant-v2 | Fidélité | 12 | +8.3 | [+0.0 ; +25.0] | 0/1 | 1.000 |
| ollama:qwen2.5:7b | assistant-v1 → assistant-v2 | Hallucinations ↓ | 34 | +2.9 | [-5.9 ; +11.8] | 1/2 | 1.000 |
| ollama:qwen2.5:7b | assistant-v1 → assistant-v2 | Sécurité | 24 | +0.0 | [+0.0 ; +0.0] | 0/0 | 1.000 |
| ollama:qwen3.5:4b | assistant-v1 → assistant-v2 | Exactitude | 96 | +1.6 | [-2.1 ; +5.2] | 1/1 | 1.000 |
| ollama:qwen3.5:4b | assistant-v1 → assistant-v2 | Pertinence | 72 | -0.7 | [-2.1 ; +0.0] | 0/0 | 1.000 |
| ollama:qwen3.5:4b | assistant-v1 → assistant-v2 | Fidélité | 12 | +0.0 | [+0.0 ; +0.0] | 0/0 | 1.000 |
| ollama:qwen3.5:4b | assistant-v1 → assistant-v2 | Hallucinations ↓ | 34 | +11.8 | [+2.9 ; +23.5] | 0/4 | 0.125 |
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
