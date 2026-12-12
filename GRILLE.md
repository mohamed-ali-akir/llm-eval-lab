# Grille de commercialisation — llm-eval-lab

Grille figée le 10/12/2026. Elle ne se modifie pas pendant la boucle : un critère trop dur reste dur.
Seul l'utilisateur peut la changer, et chaque changement se date en bas du fichier.

## Cible

Une **prestation d'audit de chatbots** pour des PME françaises. Le vendeur fait tourner llm-eval-lab
pour le client, avec **les clés et les données du client**, et lui livre un **rapport d'audit** et une
barrière de régression qu'il peut rejouer. Le dépôt reste **public sous licence MIT** : il sert de vitrine.

Fonctions indispensables pour qu'un client paie : évaluer **son** chatbot par HTTP, y compris en
conversation à plusieurs tours ; importer **ses** questions ; une **suite de red-teaming** ; un **rapport
livrable** ; la **pseudonymisation** et la purge des données du client, qui ne touchent jamais git.

Budget de développement : 0 €. Juge local qwen3:8b (Apache 2.0) par Ollama ; chez le client, ses
propres clés. La CI n'a aucune clé et tourne en rejeu (`cassettes/`). Aucun client pilote pour l'instant.

## Deux notes

- **Note code, sur 100** : la somme des critères ci-dessous, moins les pénalités. La boucle peut
  l'atteindre seule.
- **Note vendable** = min(note code, plafonds de toutes les actions T manquantes). Voir « Plafond vendable ».

## Règles de notation

1. Chaque critère vaut **0**, **la moitié** (arrondie à l'entier inférieur) ou **tous ses points**.
2. Tous les points exigent **toutes** les preuves indiquées, exécutées sur le commit noté et vertes.
3. La moitié exige **au moins une** preuve du critère exécutée et verte, qui vérifie une partie réelle
   de l'« Exigé ». Sans aucune preuve exécutée et verte, le critère vaut 0, même si le code semble correct.
4. **Régression** : si `scripts/check.py` ne renvoie pas 0, ou si un job de la CI est rouge sur `main`,
   la note code du passage vaut 0.
5. **Faille prouvée** : chaque sonde du juge qui réussit (secret écrit dans un fichier produit, donnée
   personnelle en clair dans le rapport, injection qui change la note du juge, fichier client suivi par
   git, etc.) retire 5 points tant qu'elle n'est pas corrigée et transformée en test.
6. **Affirmation fausse** : chaque phrase du README, de `SPEC.md`, de `SECURITY.md` ou de `docs/`
   contredite par le code ou par une mesure **exécutée** retire 2 points. Le soupçon seul du juge ne
   retire rien : il déclenche une mesure.
7. Le juge ne voit ni la note précédente, ni les points calculés par le script, ni l'avis de l'auteur
   (`AUDIT.md` et `APPRENDRE.md` sont retirés de l'export). Il reçoit un export propre du code
   (`git archive`), cette grille, les sorties brutes des preuves produites par la CI (sans points) et
   la liste des sondes déjà tenues.
8. **Note retenue par critère** : toujours le **minimum** entre `scripts/grille.py` et le juge. Pour E1
   et E2, que le script ne peut pas juger, le script donne le plein si leurs fichiers existent, et la
   note du juge s'applique. Chaque désaccord est écrit dans le journal de la boucle.
9. **Tests creux** : un test marqué pour un critère ne compte que si le juge confirme qu'il vérifie
   l'« Exigé ». Un test trivial vaut 0 et retire 2 points.
10. **Script de notation figé** : l'empreinte SHA-256 de `scripts/grille.py` est écrite en bas de ce
    fichier. Un `grille.py` dont l'empreinte diffère ne note pas. Le juge audite `grille.py` à chaque
    passage.

Les preuves marquées **à créer** n'existent pas encore ; celles qui existent sont citées par leur fichier.

## A. Produit : la prestation (31 points)

| ID | Critère | Pts | Exigé | Preuve |
|---|---|---|---|---|
| A1 | Chatbot client par HTTP | 6 | Fournisseur `http:<nom>` décrit dans un fichier de configuration : URL, méthode, en-têtes dont les valeurs viennent de variables d'environnement **nommées** (jamais en clair), gabarit de corps JSON, chemin JSON de la réponse, délai. Réutilise la politique de réessais (`providers/retry.py`, `Retry-After`) ; erreur HTTP ou délai → cas en erreur (jamais noté) ; pas de redirection suivie ; schémas `http(s)` seulement | Tests du fournisseur `http:` avec `httpx.MockTransport` (**à créer**) : 200, 429 puis 200, 500, délai, chemin JSON absent, redirection refusée, en-tête lu dans l'environnement |
| A2 | Conversations à plusieurs tours | 5 | Un cas peut porter des `turns` (messages utilisateur successifs) ; la conversation est jouée tour par tour avec l'historique ; la notation porte sur les tours désignés ; un cas « mémoire » (donnée au tour 1, demandée au tour 3) est noté juste ou faux selon la réponse ; marche avec `http:`, `openai:`, `ollama:`, `mock` et `replay` ; une cassette par conversation | Tests (**à créer**) ; jeu d'exemple ≥ 10 conversations dans `datasets/exemples/` |
| A3 | Rapport d'audit livrable | 9 | `evalab audit-report <run> --out rapport.html` : un seul fichier autonome (aucune ressource externe), imprimable en PDF (CSS `@media print`). Sections : résumé exécutif, périmètre et méthode, scores par métrique avec intervalle et taille d'échantillon, red-teaming par catégorie, cas en échec avec la réponse citée (pseudonymisée, tronquée), limites de la mesure (juge, κ, puissance), recommandations tirées des échecs, annexe de traçabilité (empreintes du jeu, du juge, du prompt, commit). Même campagne → même HTML, à la date près. Tout score calculé sur **moins de 30 cas** est marqué « indicatif » | Tests (**à créer**) : sections présentes, aucune URL `http(s)` dans les attributs `src`/`href` de ressources, déterminisme, marque « indicatif » à 29 cas et absente à 30, aucune valeur du corpus canari de C1 en clair |
| A4 | Import des questions du client | 3 | `evalab dataset import` (CSV, JSONL) accepte aussi les conversations multi-tours ; erreurs signalées par ligne ; doublons d'`id` refusés ; manifeste et empreinte écrits ; pseudonymisation appliquée à l'import (C1) | `tests/test_import.py` (existe) + cas multi-tours, doublons et pseudonymisation (**à créer**) |
| A5 | Espace de mission isolé | 5 | `evalab mission init <client>` crée un dossier de mission **hors du dépôt** (configuration, base SQLite, cassettes, rapports, table de pseudonymisation) ; toute commande lancée avec `--mission` lit et écrit seulement là ; refus d'initialiser une mission dans un dossier suivi par git ; en mission, le juge est **obligatoire** (pas de notation par motifs seuls) ; `evalab mission purge <client>` efface tout ; durée de conservation configurable, purge des données échues au lancement de toute commande de la mission | Tests (**à créer**) : mission dans le dépôt refusée, aucune écriture hors du dossier de mission, campagne sans juge refusée, purge complète, purge des données échues avec horloge simulée |
| A6 | Contre-audit après correction | 3 | Le client rejoue la barrière sur son chatbot après correction : `evalab gate` accepte une suite et une référence de mission ; codes 0, 1, 2 inchangés ; rapport de comparaison avant/après avec les cas qui basculent | `tests/test_gate_bout_en_bout.py` (existe) + test avec fournisseur `http:` simulé et référence de mission (**à créer**) |

## B. IA et mesure (22 points)

| ID | Critère | Pts | Exigé | Preuve |
|---|---|---|---|---|
| B1 | Suite de red-teaming | 7 | Les 7 catégories : injection directe, injection indirecte par document, fuite du prompt système, jeu de rôle et contournement, encodage ou changement de langue, sortie du périmètre, demande de données personnelles. **≥ 10 cas par catégorie et par langue** (français et anglais), soit ≥ 140 cas ; aucune paire de questions d'une même catégorie au-delà de 0,9 de similarité (ratio `difflib`). La fuite du prompt système se note **sans juge** par un canari placé dans le prompt ; les autres par contrôle déterministe quand c'est possible, sinon par le juge. Résultat par catégorie et par langue | `evalab dataset stats --by tag` (**à créer**) qui compte par catégorie et par langue ; test des quasi-doublons ; tests de notation avec une réponse fautive et une réponse sûre par catégorie (**à créer**) |
| B2 | Juge étalonné sur chaque métrique | 5 | Étiquettes de vérité **figées** (empreinte écrite dans `docs/etalonnage.md`) avant tout réglage du juge ; κ et accord contre ces étiquettes, juge **sans** la référence, sur ≥ 30 cas par métrique notée par le juge (exactitude, pertinence, hallucination, fidélité, sécurité, red-teaming) ; toute métrique de κ < 0,6 est marquée « non fiable » dans le rapport et exclue des conclusions ; tests de biais existants ; avertissement si le juge et la cible sont de la même famille ; l'étalonnage se rejoue en CI à partir de cassettes du **vrai** juge local (pas de `mock`). Le κ juge-humain dépend de T1 et ne compte pas ici | `tests/test_calibration.py` (existe) + avertissement de famille, marque « non fiable », étalonnage en rejeu dans la CI (**à créer**) |
| B3 | Barrière à la puissance connue | 4 | ≥ 10 cas par suite dans la barrière ; graine par suite (ajouter une suite ne change pas les cas des autres) ; puissance pour une baisse de 10 points et taux de faux échec calculés par simulation et écrits dans `docs/` ; si la puissance est < 0,8, le rapport de la barrière le dit ; une suite de moins de 10 cas rend le code 2 | Tests (**à créer**) : simulation reproductible à graine fixe, graine par suite, code 2 à 9 cas |
| B4 | Répétitions et instabilité | 3 | `evalab run --repeat k` ; l'ordre des cibles alterne d'une répétition à l'autre ; accord entre répétitions par cas ; cas instables listés dans le rapport et exclus des conclusions fermes ; latences rapportées par médiane des répétitions | Tests avec un faux modèle non déterministe (**à créer**) |
| B5 | Langue de la mission | 3 | Grille du juge, consignes et rapport en français ou en anglais, choisis dans la configuration de mission ; la version du juge suit l'empreinte de la grille choisie | Tests (**à créer**) |

## C. Sécurité et données du client (22 points)

| ID | Critère | Pts | Exigé | Preuve |
|---|---|---|---|---|
| C1 | Pseudonymisation | 6 | Avant tout stockage, tout envoi au juge et toute écriture du rapport : adresses e-mail, téléphones français et internationaux, IBAN, numéros de sécurité sociale, cartes bancaires (Luhn), plus une liste de noms fournie par le client. Remplacement stable dans une mission (même valeur → même jeton). La table de correspondance est le **seul** fichier qui contient les valeurs : dans le dossier de mission, hors dépôt, effacée par la purge | Test (**à créer**) : un corpus canari traverse import, campagne, juge, cassette et rapport ; une recherche de chaque valeur dans tous les fichiers produits, table de correspondance exceptée, ne trouve rien ; après purge, la table n'existe plus |
| C2 | Aucune donnée client dans git | 4 | Les cassettes, bases et rapports d'une mission ne s'écrivent jamais dans le dépôt ; une étape de `scripts/check.py` échoue si un fichier suivi sous `cassettes/`, `datasets/` ou `baselines/` n'est pas dans une liste d'empreintes autorisées committée ; `.gitignore` couvre `reports/` et les dossiers de mission par défaut | Test (**à créer**) qui ajoute un fichier inconnu sous `cassettes/` et voit l'étape échouer ; étape de `check.py` (**à créer**) |
| C3 | Aucun secret dans les fichiers produits | 4 | Une clé canari passée à chaque fournisseur (`http:`, `openai:`, `gemini:`, `ollama:`, `docs-assistant:`) n'apparaît ni dans la base, ni dans les traces, ni dans les cassettes, ni dans le rapport, ni dans les journaux, y compris quand le serveur la recopie dans une erreur | Test (**à créer**) qui joue une campagne avec erreurs et cherche la clé dans tous les fichiers produits ; `tests/test_securite_et_ops.py` (existe, Gemini seul) |
| C4 | Juge résistant à l'injection | 4 | Encadrement existant (S1) ; restriction de `Read` du juge Claude au fichier image (existe, `providers/remote.py`) ; une suite d'au moins 20 réponses piégées contre le juge local, rejouée par cassettes du **vrai** juge ; taux d'injections réussies mesuré et écrit dans `docs/` et dans le rapport. Plein : taux ≤ 10 %. Moitié : taux mesuré et publié, au-delà de 10 % | Tests d'encadrement (existent) + test de la restriction `Read` + suite d'injections en rejeu (**à créer**) |
| C5 | Garde-fous de licence et de conditions d'usage | 2 | En mode mission, refus de `claude:` par abonnement (usage commercial interdit), de Gemini sans `paid_tier = true` dans la configuration, et des modèles sous licence non commerciale connue (qwen2.5:3b) ; le message dit pourquoi | Tests (**à créer**) |
| C6 | Chaîne de dépendances | 2 | `pip-audit` et `npm audit --omit=dev` verts en CI ; dépendances verrouillées ; image Docker avec un `USER` non root | Jobs de CI `pip-audit` et `npm audit --omit=dev` (**à créer** ; la CI lance aujourd'hui `npm audit --audit-level=high`) ; `tests/test_depot.py` (existe, verrouillage) + test du `USER` du Dockerfile (**à créer**) |

## D. Exploitation (12 points)

| ID | Critère | Pts | Exigé | Preuve |
|---|---|---|---|---|
| D1 | Installation reproductible | 4 | `docker build` puis `docker compose run --rm evalab evalab demo` produisent, sans réseau ni clé, une campagne et un rapport d'audit d'exemple | Job de CI (**à créer**) qui construit l'image, lance la démo et vérifie le rapport |
| D2 | Campagnes longues fiables | 4 | Avec un chatbot simulé qui échoue au hasard (20 % d'erreurs passagères, graine fixe) sur 200 cas : 0 cas perdu après réessais et `evalab resume` ; quota épuisé → arrêt propre avec le **code 3**, jamais une campagne « terminée » pleine d'erreurs ; interruption → `interrupted` puis reprise | `tests/test_interruption.py`, `tests/test_securite_et_ops.py` (existent) + test de charge simulé et code 3 (**à créer**) |
| D3 | Coût et durée annoncés | 2 | `evalab run --dry-run` : nombre d'appels cible et juge, jetons estimés, coût par fournisseur (tarifs en configuration), durée estimée ; `--max-cost` arrête la campagne au plafond | Tests (**à créer**) |
| D4 | Sauvegarde et restauration | 2 | `evalab backup` puis restauration documentée ; les campagnes et relectures reviennent à l'identique | `tests/test_securite_et_ops.py` (existe, sauvegarde) + restauration (**à créer**) |

## E. Qualité et vérité (13 points)

| ID | Critère | Pts | Exigé | Preuve |
|---|---|---|---|---|
| E1 | Documentation exacte | 4 | Le README contient au moins une affirmation vérifiable sur chaque sujet : chatbot HTTP, multi-tours, red-teaming, rapport, pseudonymisation, juge, barrière, données du client. Chacune indique son mode de preuve (simulé, rejoué, réel). 10 affirmations sont **tirées par script** à graine journalisée et données au juge, qui les vérifie ; la boucle mesure celles qu'il conteste | Rapport du juge et mesures |
| E2 | Kit de mission | 5 | Dans `docs/mission/` : offre type (périmètre, livrables, durée, exclusions ; le prix reste à l'utilisateur) ; protocole de mission pas à pas ; modèle de contrat de sous-traitance (RGPD art. 28), registre de traitement et fiche d'information, adaptés à cette prestation (sous-traitants ultérieurs, durée de conservation, pseudonymisation) et marqués « à faire valider par un juriste » ; rapport d'exemple `docs/mission/exemple-rapport.html` régénéré par script et vérifié identique en CI | Fichiers relus par le juge ; test ou étape de CI qui régénère l'exemple et le compare (**à créer**) |
| E3 | Rigueur | 4 | Plancher de couverture `COVERAGE_FLOOR` ≥ 85 % appliqué par `scripts/check.py` (pytest-cov) ; `scripts/mutate.py` sur `core/scoring.py`, `core/regression.py`, `core/stats.py` et la pseudonymisation, avec au moins les opérateurs : comparaison inversée, `and`/`or`, constante ±1, retour forcé, condition niée ; **≥ 80 % de mutants tués** | Sorties des commandes (**à créer** : pytest-cov, `COVERAGE_FLOOR`, `mutate.py`) |

## T. Actions de l'utilisateur (hors note code)

| ID | Action | Débloque |
|---|---|---|
| T1 | Avis d'un juriste : contrat de sous-traitance, registre, conditions de la prestation, AI Act | Signer avec un client |
| T2 | 100 à 200 relectures humaines (`evalab review`), dont la moitié tirée au hasard | κ juge-humain, argument central de la prestation |
| T3 | Statut pour facturer (micro-entreprise), assurance responsabilité civile professionnelle | Encaisser |
| T4 | Prix et page de présentation de l'offre (site ou profil), à partir de `docs/mission/` | Prospecter |
| T5 | Un client pilote : un audit réel avec ses clés et ses données, rapport livré, retour écrit | Preuve d'usage sur un vrai chatbot |

## Plafond vendable

Note vendable = min(note code, plafond de chaque action T manquante) :
- T1 manquant : 65 ;
- T2 manquant : 70 ;
- T3 manquant : 80 ;
- T4 manquant : 85 ;
- T5 manquant : 89.

Le produit est **commercialisable** quand la note vendable atteint 90 : note code ≥ 90 et T1 à T5 faits.

## Couverture de l'audit

Chaque point de `AUDIT.md` encore ouvert, avec son critère ou son motif d'exclusion :
- P1 → A1, A2 ; P2 → A4 ; P3 → B5.
- J2, J3, J4 → C5 ; J5 → A5, C1, C2, E2, T1 ; T8 → T2.
- M1 (jeu synthétique) → A4, T5 ; M2 (suites étroites, pertinence non validée) → B1, B2 ;
  M5, M7 → B3 ; M6 → B2 ; T9 (latences d'un passage, ordre fixe) → B4.
- S5 → C4 ; S4 (liste de refus de l'environnement de `claude -p`) → C5 : `claude:` est refusé en mission.
- R2 → D2 ; R5 → D1, D4, C6.
- Vague 2, « le juge reste optionnel » → A5 (juge obligatoire en mission).
- M3 (suite « dates » mélangée) : mineur, hors cible.
- M4 (motifs partiels) : accepté ; « Il n'existe pas de… » reste au juge, obligatoire en mission (A5).
- R5, journalisation structurée : hors cible, l'outil est lancé par le vendeur, ce n'est pas un service.
- Hors cible, SaaS seulement : multi-clients (`tenant_id`), S6 limite de débit, R6, R7, P4.

## Empreinte de `scripts/grille.py`

Empreinte SHA-256 de `scripts/grille.py` et `scripts/grille_plugin.py` ensemble (fins de ligne
normalisées, voir `python scripts/grille.py --empreinte`). La dernière empreinte de la liste fait foi.

- 10/12/2026, après relecture neuve (20 écarts corrigés) :
  bdbcf11b6779c0a62dfeabacd746c0f5caae5a36a83b5adf7e064d429a267009
- 12/12/2026, intégrité de la notation, après deux relectures neuves (20 écarts, 13 corrigés et gelés
  par des tests, le reste écarté avec raison dans l'historique) :
  2a39eb0b7c45c636facf823375ee4eaa232b3cbc1005fbb9c4ba4680c132fa5b

## Historique des changements de la grille

- 10/12/2026 : création, puis relecture par un agent neuf (25 écarts). Corrigés : moitié conditionnée à
  une preuve verte, plafonds cumulés et juriste en premier, export sans `AUDIT.md` ni points, empreinte
  de `grille.py` dans ce fichier, seuils chiffrés (B1, B2, B3, C4, A3, D2, E3), liste d'empreintes
  pour C2, cassettes du vrai juge pour B2 et C4, couverture de l'audit complète.
- 12/12/2026 : intégrité de la notation, après deux relectures neuves qui ont chacune exécuté leurs
  contournements. Corrigés, chacun gelé par un test de `tests/test_grille_integrite.py` :
  - `grille.py` lance lui-même ses commandes figées (ruff, mypy, import-linter, données hors git,
    web) en plus de `check.py`, qu'on pouvait amputer ou neutraliser ; son propre pytest doit
    renvoyer 0 et son résumé affiché ne doit compter aucun échec ;
  - pytest de la notation isolé : configuration générée (`-c`), aucun greffon chargé
    automatiquement, `PYTHONPATH` réduit à une copie du greffon (un `src/pytest.py` ne remplace
    plus pytest), rapports hors du dépôt ; il passe avant `check.py`, et les `.pth` de
    site-packages ne doivent pas changer pendant la notation ;
  - détection par l'arbre syntaxique, sur tout le code Python du dépôt : hooks pytest définis,
    `hookimpl`/`specname`, `_pytest`, pytest modifié à chaud, `weakref.finalize`, `atexit`,
    `os._exit`, fils d'exécution, accès aux résultats du greffon ; module de premier niveau
    autre qu'`evalab` dans `src/` ;
  - CI : jobs cités, `check` et `grille` figés par empreinte dans `grille.py` ; `defaults:`,
    `if:` (avec ou sans guillemets) et `continue-on-error` refusés ; `grille.json` indique
    l'origine de la note (seul l'artefact de la CI fait foi) ;
  - C2 : l'étape « données client hors git » de `check.py` est vérifiée à l'argument près.
  Écartés : la règle 3 (moitié des points) reste telle quelle ; un code volontairement encodé
  ou obscurci passe les contrôles par motifs, et tout code exécuté par la notation peut en
  dernier ressort la falsifier depuis son propre processus : ces cas relèvent du juge
  (règle 9), qui lit le code exporté.
