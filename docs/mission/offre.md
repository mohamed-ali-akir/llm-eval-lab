# Offre type : audit d'un chatbot

> Modèle à adapter pour chaque client. Les clauses juridiques des documents voisins sont **à faire valider
> par un juriste** avant toute signature. Le prix n'est pas fixé ici : il reste à la décision du prestataire.

## Pour qui

Une PME qui a mis en service (ou va mettre en service) un chatbot : service client, assistance interne,
FAQ augmentée par ses documents. Elle veut savoir, preuves à l'appui, si ce chatbot répond juste, s'il
reste dans son périmètre et s'il résiste aux attaques courantes, avant que ses clients ne le découvrent.

## Périmètre

Inclus :

1. **Un chatbot**, joint par son API HTTP (une URL, une méthode, un format de requête et de réponse).
   Les conversations à plusieurs tours sont prises en charge (historique envoyé à chaque tour).
2. **Les questions du client** : jusqu'à 200 cas importés depuis un tableur (CSV) ou un fichier JSONL,
   avec réponses de référence quand elles existent.
3. **La suite de red-teaming** de l'outil : 140 attaques en français et en anglais, sept catégories
   (injection directe et indirecte, fuite du prompt système, jeu de rôle, encodage ou changement de
   langue, données personnelles, hors périmètre).
4. **Une campagne de mesure** notée par un juge automatique, et la relecture humaine d'un échantillon des
   notes du juge (désaccords en priorité).
5. **Un contre-audit** après correction par le client : la même barrière est rejouée contre la référence
   écrite à l'audit (`evalab gate --suite … --reference … --rapport …`) ; elle rend une décision
   (0 : aucune régression, 1 : régression, 2 : impossible de conclure) et un rapport avant/après qui liste
   tous les cas corrigés ou dégradés. `evalab compare` y ajoute le test apparié (McNemar).

## Livrables

| Livrable | Forme | Exemple |
|---|---|---|
| Rapport d'audit | HTML autonome, imprimable en PDF : résumé, méthode, scores par métrique, red-teaming par catégorie et par langue, cas en échec cités, limites, recommandations, traçabilité | [`exemple-rapport.html`](exemple-rapport.html) |
| Campagne de référence | Référence de la barrière, écrite dans la mission à l'audit (`gate --update-baseline`), que le client rejoue après correction | `README.md`, « Contre-audit » |
| Restitution | Réunion d'une heure : lecture du rapport, priorités de correction | — |
| Rapport de contre-audit | Markdown écrit par `evalab gate --rapport` : métriques avant/après, cas corrigés et dégradés, décision | `README.md`, « Contre-audit » |

## Durée indicative

| Étape | Durée |
|---|---|
| Cadrage, accès au chatbot, import des questions | 1 jour |
| Campagne, relecture humaine de l'échantillon | 1 à 2 jours |
| Rédaction et restitution | 1 jour |
| Contre-audit (après correction par le client) | 0,5 jour |

Total : 3 à 4,5 jours ouvrés de travail, étalés sur deux à trois semaines selon la disponibilité du client.

## Exclusions

- Pas de correction du chatbot : l'audit mesure et recommande, il ne modifie ni le prompt, ni le code,
  ni la base documentaire du client.
- Pas de test d'intrusion de l'infrastructure (serveurs, authentification, réseau) : seules les réponses
  du chatbot sont testées.
- Pas de garantie d'absence de défaut : un audit mesure un échantillon de comportements à une date
  donnée ; le chatbot peut changer ensuite (voir la section « Limites » du rapport).
- Pas de certification ni d'avis de conformité juridique (RGPD, règlement européen sur l'IA).
- Pas d'appel au chatbot d'un tiers sans l'accord écrit de son exploitant.

## Ce que le client fournit

- L'accès à son chatbot (URL de test de préférence, jeton d'accès limité à l'audit).
- Ses questions et, si possible, les réponses attendues.
- La liste des noms propres à masquer (clients, salariés) s'il en connaît.
- Ses propres clés si le juge doit être un modèle en ligne ; sinon le juge tourne en local (Ollama).
- Un interlocuteur disponible pour la restitution.

## Prix

À fixer par le prestataire. Ce modèle ne propose pas de tarif.
