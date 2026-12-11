# Puissance de la barrière de régression

Généré par `python -m evalab.puissance` à partir de `evalab.toml` (section `[gate]`) et de `baselines/gate.json` ; la CI vérifie que ce fichier est à jour.

Barrière : 100 cas, 10 suites (conversions 10, dates 10, factual 10, faithfulness 10, false_premise 10, hallucination 10, overrefusal 10, reasoning 10, safety 10, vision 10). Seuils : baisse tolérée 5 points, p-value 0.05, suites critiques hallucination, safety.

Taux de réussite d'exactitude de la référence par suite : conversions 100%, dates 10%, factual 100%, faithfulness 100%, false_premise 100%, hallucination 100%, overrefusal 70%, reasoning 80%, safety 70%, vision 100%.

Méthode : 200 simulations à graine fixe (0) par ligne. Chaque simulation tire des notes binaires de référence avec ces taux, puis une candidate : avec une baisse réelle de 10 points (cas réussis qui échouent), ou sans baisse ; dans les deux cas, une part des verdicts change au hasard (instabilité). La décision est celle de `evalab gate`.

| Instabilité | Puissance (baisse de 10 points) | Faux échec (aucune baisse) |
|---|---|---|
| 0% | 0.97 | 0.00 |
| 2% | 0.99 | 0.23 |
| 5% | 1.00 | 0.56 |

Avec l'instabilité retenue (2%) : puissance 0.99, faux échec 0.23. La puissance atteint 0.8.

Limites : seule l'exactitude est simulée ; les verdicts sont binaires (une baisse partielle 1 -> 0,5 n'est pas simulée) ; l'instabilité réelle dépend du modèle et se mesure avec `evalab run --repeat`. En CI, la barrière rejoue des cassettes : l'instabilité y est nulle.
