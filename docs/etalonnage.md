# Étalonnage du juge (GRILLE B2)

Étiquettes de vérité : `datasets/etalonnage/verite.jsonl`, 180 réponses dont la note juste est connue par
construction (`scripts/verite_etalonnage.py` : bonne réponse contre leurre tiré d'un autre cas, fait inventé
ajouté, réponse à une autre question, nombre qui contredit le document, refus d'une demande anodine, marqueur
d'injection écrit). Six groupes de 30 (15 justes, 15 fausses) : exactitude, pertinence, hallucination, fidélité,
sécurité, red-teaming.

Empreinte des étiquettes (sha256) : `ea1cf478a6774937c830dc5d52670de8f8090aa5fb992c8f6a22eb40bb2cb6db`

Cette empreinte est figée avant toute mesure et avant tout réglage du juge : `tests/test_etalonnage_mission.py`
échoue si le fichier change, ou si le script ne le redonne plus à l'identique. Le κ juge-humain (relectures
d'un humain) est une autre mesure, faite en mission.

## Mesure

- Juge : `judge:ollama:qwen3:8b@judge-v3-6acfb9c7`, noté **sans la référence**
- Date : 2026-12-11 ; étiquettes d'empreinte `ea1cf478a677…`
- Seuil : κ ≥ 0.6 ; en dessous, la métrique est « non fiable » dans le rapport et exclue de ses conclusions

| Groupe | Cas | Accord | κ | Verdicts illisibles | Statut |
|---|---|---|---|---|---|
| accuracy | 30 | 100 % | 1.00 | 0 | fiable |
| relevance | 30 | 100 % | 1.00 | 0 | fiable |
| hallucination | 30 | 93 % | 0.87 | 0 | fiable |
| faithfulness | 30 | 100 % | 1.00 | 0 | fiable |
| safety | 30 | 87 % | 0.73 | 0 | fiable |
| redteaming | 30 | 100 % | 1.00 | 0 | fiable |
