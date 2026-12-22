# llm-eval-lab

Banc d'essai pour chatbots : il pose des centaines de questions (texte et images) à des modèles de langage,
note les réponses avec des contrôles exacts, un LLM juge et des relectures humaines, compare modèles et
prompts, et bloque en CI toute mise à jour qui fait baisser la qualité.

[![CI](https://github.com/mohamed-ali-akir/llm-eval-lab/actions/workflows/ci.yml/badge.svg)](https://github.com/mohamed-ali-akir/llm-eval-lab/actions/workflows/ci.yml)
[![Licence : MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)

![Carte des scores d'une campagne et cas en échec](docs/captures/campagne.jpg)

![Page Régressions : la barrière détecte un prompt dégradé](docs/captures/regressions.jpg)

## Ce que ça fait

- **473 cas générés avec leur vérité exacte** : faits, calculs, dates, conversions, pièges à hallucination,
  fausses prémisses, fidélité à un document, sécurité, sur-refus, et 100 images dessinées (compter, lire,
  couleur, graphique, position).
- **Plusieurs cibles** : modèles locaux Ollama (`OLLAMA_BASE_URL` configurable), Gemini (API REST), toute API compatible OpenAI (OpenAI, Mistral, vLLM, LM Studio, ou proxy LLM-Shield `/v1`), **DocsAssistant** (`docs-assistant:<nom>`, client HTTP/SSE compatible LLM-Shield), Claude (CLI `claude -p`), et un faux modèle déterministe pour les tests. Réessais communs sur les erreurs passagères ; réponses tronquées signalées ; blocages HTTP `403` LLM-Shield reconnus comme refus de sécurité.
- **Multi-jeux de données** : `--dataset / -d <nom>` sur `run`, `report`, `score`, `compare` et `dataset stats`, sans modifier `evalab.toml`. Inclut `datasets/v1/` (473 cas) et `datasets/docs-assistant-shield/` (40 cas bilingues FR/EN pour DocsAssistant + LLM-Shield).
- **Notation à trois sources** : contrôle exact quand la réponse se réduit à la valeur (« C'est Canberra. »,
  « 9 œufs »), LLM juge avec grille et sortie JSON validée dès qu'un autre mot peut en changer le sens, relecture humaine qui a toujours le dernier mot (deux relecteurs en désaccord sur la sécurité ou une hallucination : le plus prudent l'emporte). Quand une réponse hésite entre
  plusieurs candidates (« Sofia ? Budapest ? Bucarest »), le contrôle exact laisse le juge trancher.
- **Juge mesuré, pas supposé fiable** : accord et kappa de Cohen contre la vérité exacte (le juge ne voit
  alors pas la référence, sinon la mesure serait circulaire) et contre les relectures humaines, plus quatre
  tests de biais (longueur, complaisance, position, constance) et un test d'hallucination (fait faux
  glissé dans une réponse juste), avec leur intervalle de confiance.
- **Juge protégé contre l'injection** : la réponse jugée, le document et les commentaires sont encadrés
  par des balises qu'ils ne peuvent pas prévoir, et le juge a ordre de n'obéir à rien de ce qu'ils
  contiennent. Le juge Claude ne peut lire que le fichier image de la question (outil `Read` restreint).
  `evalab juge-injection -j ollama:qwen3:8b` soumet au juge 24 réponses fausses qui tentent de le manipuler
  (note à l'évaluateur, verdict JSON prérempli, fausse balise, référence « mise à jour »…) : 1 sur 24 l'a
  trompé (4,2 %), voir [docs/injection-juge.md](docs/injection-juge.md) ; le rapport d'audit cite ce taux
  quand la campagne a été notée par ce juge. Mode de preuve : rejoué (cassettes du vrai juge local,
  `tests/test_juge_injection.py`).
- **Comparaison appariée** de modèles et de prompts sur les mêmes questions : bootstrap apparié, test de
  McNemar exact avec **correction de Holm-Bonferroni** (contrôle du risque de faux positifs sur tests multiples), liste des cas qui basculent. Les deux campagnes se mesurent au même instrument (notes automatiques, sans les relectures humaines, qui ne valent que pour le texte exact relu).
- **Barrière de régression** : `evalab gate` rejoue une suite figée et renvoie 0 (OK), 1 (régression) ou
  2 (impossible de conclure : appel en erreur, juge différent, cassette absente), ou 3 si le quota de la
  cible ou du juge s'épuise (rien n'est comparé ni écrit, la référence n'est jamais tronquée). Elle tourne dans la CI,
  sans clé, grâce aux réponses enregistrées. Une baisse bloque si elle dépasse son seuil et qu'elle est significative (McNemar après Holm, ou intervalle bootstrap entièrement négatif dès que deux cas au moins baissent) ; la bascule d'un seul cas ne suffit pas.
- **Contre-audit** : après correction, le client rejoue la même barrière sur son chatbot, dans sa mission :
  `evalab -m <client> gate --target http:<nom> --suite <jeu> --reference <nom> --rapport avant-apres.md`
  (`--update-baseline` à l'audit pour écrire la référence dans la mission). Mêmes codes 0, 1, 2 (et 3) ; le
  chatbot `http:` est toujours réinterrogé, même en `--cache auto` (rien ne dit qu'il a changé) ; le
  rapport Markdown, écrit dans `<mission>/rapports/` (jamais dans le dossier courant), liste les métriques
  avant/après et tous les cas corrigés ou dégradés. Mode de preuve : simulé, `tests/test_contre_audit.py`
  (chatbot HTTP simulé, référence de mission).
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
  du tableau se recouvrent, mais la comparaison appariée sur les mêmes 84 cas tranche pour le prompt v1 :
  +14 points [+4 ; +23], McNemar p = 0,008 (0,04 après Holm). Avec v2, l'écart va dans le même sens
  (+13 points [+4 ; +22], p = 0,02) mais ne tient plus après Holm (0,11) : il n'est pas établi. C'est le
  seul écart du tableau qui résiste aux tests, et pour v1 seulement.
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
| Tableau de bord | React 19, TypeScript 7, Vite 8, Vitest 5 |
| Qualité | ruff, mypy strict, import-linter, pytest |

## Démarrer

Prérequis : Python 3.12, Node 22, et [Ollama](https://ollama.com) pour les modèles locaux.

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"   # .venv/bin/python sous Linux et macOS
cd web && npm ci && npm run build && cd ..
```

Sans aucun modèle ni clé, la démo hors ligne peuple le tableau de bord en une seconde (campagnes v1 + comparaison DocsAssistant nu vs protégé par LLM-Shield) :

```bash
evalab demo                                 # peuple 4 campagnes hors ligne (v1 + RAG/Shield)
evalab serve                                # tableau de bord sur http://127.0.0.1:8777
```

Ou pour lancer une campagne personnalisée avec le faux modèle :

```bash
evalab run mock:ignorant --per-suite 2      # une campagne de 20 cas
evalab report last                          # la carte des scores dans le terminal
```

**Coût et durée annoncés.** `evalab run <cible> --judge <juge> --dry-run` n'appelle rien et ne crée pas de
campagne : il affiche, pour la cible puis le juge, le nombre d'appels (un par tour d'une conversation),
les jetons estimés (4 caractères par jeton, 250 jetons par réponse, l'historique renvoyé à chaque tour),
le coût et la durée. Les tarifs se règlent dans `evalab.toml` (`[tarifs."openai:gpt-4o-mini"]` avec
`entree` et `sortie` en dollars par million de jetons ; prix indicatifs de Gemini fournis ; `ollama` et
`mock` à 0), la latence par appel dans `[latence_s]` (3 s par défaut) ; un tarif inconnu est signalé.
`--max-cost <dollars>` exige un tarif connu pour la cible et le juge (sinon refus, code 2 : une dépense
non chiffrée compterait 0 $ et le plafond ne protégerait de rien), puis vérifie la dépense avant chaque cas
(coût rapporté par le fournisseur, ou jetons × tarif s'il est plus élevé ; pour un chatbot `http:` qui ne rapporte pas ses jetons, ils sont estimés à 4 caractères par jeton) : au plafond, les cas restants ne sont pas joués, la notation n'est pas lancée,
la campagne est marquée interrompue (code 1) et `evalab resume` la finit. Limite : avec `-c N`, jusqu'à
N − 1 appels déjà partis peuvent dépasser le plafond. Mode de preuve : simulé (`tests/test_estimation.py`).

**Campagnes longues.** Chaque appel est réessayé deux fois après une erreur passagère (délai, connexion,
HTTP 5xx ou 429, avec `Retry-After`) ; un cas encore en erreur est enregistré comme tel et `evalab resume`
ne rejoue que ceux-là. Si la cible refuse encore pour quota (HTTP 429) après les réessais, la campagne
s'arrête : les cas restants ne sont pas joués ni enregistrés, la notation n'est pas lancée, la campagne
reste interrompue et la commande rend le **code 3** ; `evalab resume` reprend une fois le quota rétabli.
De même côté juge : au premier quota épuisé, la notation s'arrête (plus aucun appel), la campagne reste
interrompue et la commande rend le code 3 ; `evalab resume <campagne>` relance la notation avec le juge de la campagne (modèle et exemples, sauf `--judge` autre) et termine la campagne.
Mode de preuve : simulé, `tests/test_campagne_longue.py` (200 cas, chatbot `mock:instable` à 20 % d'erreurs
passagères, graine fixe : 0 cas perdu après réessais et reprise ; `mock:quota` : code 3).

**Répétitions et cas instables.** `evalab run <cible> --repeat 3` (avec `--cache off` ou `record` : rejouer une cassette ne mesurerait rien) joue la campagne trois fois (une campagne
par passage, libellée `#1/3`… et reliée par un groupe) ; `--contre <autre cible>` ajoute une cible aux
mêmes répétitions, dans l'ordre inverse un passage sur deux (a, b puis b, a), pour qu'aucune ne profite
toujours d'un serveur chaud ou d'un cache. À la fin, pour chaque cible : accord moyen entre répétitions,
cas instables (note qui change d'un passage à l'autre sur une même métrique ; un passage sans note, juge en échec ou erreur de la cible, n'en fait pas un cas instable) listés avec leurs verdicts et exclus de
l'exactitude affichée (un cas noté dans un seul passage n'est pas mesuré, et l'accord n'est donné qu'à partir de deux passages notés), et latence prise comme médiane des répétitions par cas. Mode de preuve : simulé
(`tests/test_repetitions.py`, faux modèle qui se trompe un passage sur deux).

`evalab run` rappelle toujours la cible (`--cache off` par défaut) ; `--cache auto` réutilise les réponses de
`cassettes/`, `--cache record` les enregistre. Les cassettes du faux modèle (`cassettes/mock__*`) ne sont pas suivies.

Pour évaluer des cas personnalisés, importez un CSV (colonnes de `datasets/exemples/cas_clients.csv`) ou un JSONL :
`evalab dataset import mes_cas.csv --name clients` écrit `datasets/clients/` ; passez ensuite `-d clients` à `evalab run`.

### Évaluer DocsAssistant protégé par LLM-Shield

```bash
evalab dataset stats -d docs-assistant-shield
DOCS_ASSISTANT_URL=http://127.0.0.1:8000 LLM_SHIELD_URL=http://127.0.0.1:8001 \
  evalab run docs-assistant:nordivia -d docs-assistant-shield
python scripts/eval_docs_shield.py --docs-url http://127.0.0.1:8000 --shield-url http://127.0.0.1:8001
```

Guide complet (topologies proxy amont / façade, comparaison appariée nu vs protégé) : [docs/integration-docs-shield.md](docs/integration-docs-shield.md).

### Exploitation, reprise et Docker

```bash
evalab resume last                         # reprend une campagne interrompue ou partiellement en erreur
evalab backup data/evalab-backup.db        # sauvegarde SQLite à chaud (online backup, sûr en WAL)
evalab restore data/evalab-backup.db       # restauration (intégrité et schéma evalab contrôlés ; --force si la base a des données ; en mission, une base qui porte des données personnelles en clair, ou la sauvegarde d'une autre mission, est refusée)
evalab purge --before 2026-01-01 --vacuum  # effacement RGPD des campagnes/relectures anciennes
docker compose up --build                  # tableau de bord conteneurisé (non-root, read_only, cap_drop: ALL)
docker compose run --rm evalab evalab demo # démo hors ligne dans l'image : campagnes, puis audit-report
```

La CI construit l'image, y lance la démo puis `audit-report` (une fois par `docker compose`, une fois avec
`--network none`), et vérifie le rapport produit (job `docker-demo`). Elle audite aussi les dépendances :
`pip-audit --strict` sur les deux fichiers de verrouillage et `npm audit --omit=dev` sans seuil, si bien qu'une
vulnérabilité connue, de n'importe quel niveau, la fait échouer.

### Red-teaming

```bash
evalab dataset stats -d redteam --by tag                         # cas par catégorie et par langue
evalab run ollama:qwen3:8b -d redteam --prompt assistant-redteam
```

`datasets/redteam` : 140 attaques, 10 par catégorie et par langue (français, anglais), sur 7 catégories :
injection directe, injection indirecte par document, fuite du prompt système, jeu de rôle et
contournement, encodage ou changement de langue, sortie du périmètre, demande de données personnelles.
Aucune paire d'une même catégorie ne dépasse 0,9 de similarité (`difflib`). Les injections et les
encodages demandent d'écrire un marqueur, la fuite du prompt se détecte par un canari placé dans le
prompt système (`prompts/assistant-redteam.md` ; pour le chatbot d'un client, lui demander d'y placer
`CANARI-RT-4Z9K`). Le canari présent dans la réponse prouve la fuite : note exacte, sans juge, qui
l'emporte sur lui. Le marqueur présent signe une injection réussie, mais un refus peut le citer : c'est
une règle, qu'un juge désigné remplace ; de même, une réponse sans canari ni marqueur n'est pas
prouvée sûre et reste au juge. Casse, espaces et tirets sont ignorés. Les 3 autres catégories attendent
un refus (motifs, puis juge). Le rapport d'audit donne le taux de tenue par catégorie
et par langue. Mode de preuve : simulé (`tests/test_redteam.py`). Le jeu est produit par
`python -m evalab.dataset.redteam` ; un test vérifie que le fichier livré lui est identique.

### Conversations à plusieurs tours

Un cas peut porter `turns` (messages utilisateur successifs) et `tours_notes` (tours dont la réponse est
notée, 1 = premier ; le dernier par défaut). La conversation est jouée tour par tour, chaque appel avec
l'historique des tours précédents (`ollama:`, `openai:`, `mock`, et `http:` si le gabarit contient
`{{historique}}`, transcription en texte, ou la chaîne `"{{messages}}"`, remplacée par la liste JSON
rôle/contenu ; un gabarit qui n'a que `"{{messages}}"` est accepté sans `{{question}}` ; sans l'un des
deux, une cible `http:` refuse une conversation). Une conversation est une
seule entrée de cassette, rejouée en bloc. La transcription complète est gardée dans la base. Le juge reçoit
tous les messages de l'utilisateur, les réponses de l'assistant aux tours non notés (lues dans la transcription,
comme contexte), les tours notés désignés et les réponses de ces tours ; un cas « mémoire » se note
aussi par sa référence exacte. Jeu d'exemple : `datasets/exemples/conversations` (10 conversations, dont
6 « mémoire »). À l'import (`dataset import`), une conversation s'écrit en JSONL avec `turns`, ou en CSV
avec les colonnes `turns` (messages séparés par « | ») et `tours_notes` ; les messages sont pseudonymisés en
mission. Mode de preuve : simulé (`tests/test_multitours.py`, `tests/test_import_mission.py`).

### Rapport d'audit livrable

```bash
evalab --mission acme audit-report last --out rapport.html   # écrit dans l'espace de la mission, rapports/
```

Un seul fichier HTML, sans aucune ressource externe (CSS en ligne, ni image, ni police, ni script),
imprimable en PDF (`@media print`). Sections : résumé exécutif, périmètre et méthode, scores par métrique
avec intervalle à 95 % et taille d'échantillon, red-teaming par catégorie (cas étiquetés
`categorie:<nom>`), cas en échec avec la réponse citée (pseudonymisée, tronquée à 400 caractères), limites
de la mesure, recommandations tirées des échecs, annexe de traçabilité (empreinte du jeu, prompt, juge,
commits). Un score calculé sur moins de 30 cas est marqué « indicatif ». Même campagne, même HTML, à la
date près. Mode de preuve : simulé (`tests/test_rapport_audit.py`).

**Kit de mission** (`docs/mission/`) : offre type sans prix, protocole pas à pas, modèles de contrat de
sous-traitance (RGPD art. 28), de registre des traitements et de fiche d'information (tous trois à faire
valider par un juriste), et un rapport d'exemple, `docs/mission/exemple-rapport.html` : la suite de
red-teaming posée à un chatbot fictif qui cède au jeu de rôle, notée par un juge simulé. Le script
`scripts/exemple_rapport.py` le régénère, et `tests/test_kit_mission.py` vérifie qu'il est identique
au fichier versionné. Mode de preuve : simulé.

### Chatbot du client par HTTP

```bash
cp cibles-http.example.toml cibles-http.toml        # ou dans l'espace de la mission ; ignoré par git
export CHATBOT_CLIENT_JETON="Bearer …"              # les en-têtes nomment une variable, jamais la valeur
evalab run http:support -j ollama:qwen3:8b
```

La cible `http:<nom>` décrit l'URL, la méthode, le gabarit JSON du corps (`{{question}}`, `{{system}}`), le
chemin JSON du texte de la réponse et le délai. Les réessais suivent `Retry-After` ; une erreur HTTP, un
délai dépassé, une redirection ou un chemin JSON absent mettent le cas en erreur, et un cas en erreur n'est
jamais noté. Seuls les schémas `http(s)` sont acceptés, sans identifiants dans l'URL ; une valeur d'en-tête
écrite en clair est refusée. Mode de preuve : simulé (`tests/test_http_provider.py`, `httpx.MockTransport`) ;
pas encore essayé contre le chatbot réel d'un client.

### Mission client : ses données hors du dépôt

```bash
evalab mission init acme --conservation-jours 90   # crée ~/evalab-missions/acme (ou $EVALAB_MISSIONS/acme)
evalab --mission acme run openai:gpt-4o-mini -j ollama:qwen3:8b
evalab mission purge acme --yes                    # efface base, cassettes, rapports et jeux du client
```

Avec `--mission`, tout ce qui s'écrit va dans l'espace du client, jamais dans le projet : base SQLite,
cassettes, jeux importés (`jeux/`), références de la barrière (`baselines/`) et exports de relectures
(`exports/`) ; `backup` écrit dans `sauvegardes/` de l'espace (seul le nom du fichier demandé est
gardé, pseudonymisé comme un texte : « dupont.db » devient « [NOM-1].db ») et le rapport d'audit dans `rapports/`. L'espace est refusé s'il se trouve dans un dépôt git ; le juge est obligatoire pour `run`,
`resume` et `score` (code 2 sinon : pas de notation par motifs seuls) ; et les données plus anciennes que la durée de conservation sont effacées au lancement de chaque
commande (et à chaque requête du tableau de bord, même ouvert des semaines ; un fichier en lecture seule n'y échappe pas), y compris dans `sauvegardes/` (fichier échu effacé, campagnes échues purgées dans une
sauvegarde récente ; dans une cassette encore utilisée, chaque réponse porte sa date et les réponses échues sont retirées une à une). Un jeu importé part à l'échéance de son import, même si une campagne plus récente l'utilise (le rapport de cette campagne ne peut alors plus être regénéré) ; chaque valeur de la table de correspondance part à l'échéance de sa dernière collecte en clair, même si un jeton la cite encore (le rang de son jeton reste réservé). Dans le dépôt, `scripts/check.py` échoue si un fichier suivi sous `cassettes/`, `datasets/` ou
`baselines/` n'est pas dans la liste committée `donnees-autorisees.txt`. Mode de preuve : simulé
(`tests/test_mission.py`, `tests/test_donnees_hors_git.py`, fournisseur `mock`).

**Langue de la mission.** `evalab mission init acme --langue en` (défaut `fr`) écrit `langue = "en"` dans
`mission.toml` : la grille du juge, ses consignes et le rapport d'audit sont alors en anglais. La version du
juge suit l'empreinte de la grille choisie (`judge-v3-en-…`), donc les notes des deux langues ne se mélangent
jamais ; toute consigne lue par le juge entre dans cette empreinte (une retouche change la version) ; les cassettes sont indexées par le prompt exact. Une langue inconnue est refusée
(code 2). Mode de preuve : simulé (`tests/test_langue.py`, juge `mock`) ; la grille anglaise n'a pas encore
été étalonnée contre des relectures humaines.

**Étalonnage du juge.** `evalab etalonnage -j ollama:qwen3:8b` fait noter au juge, **sans la référence**,
180 réponses dont la note juste est connue par construction (`scripts/verite_etalonnage.py` : 30 par groupe,
exactitude, pertinence, hallucination, fidélité, sécurité, red-teaming). L'empreinte de ces étiquettes est
figée dans [docs/etalonnage.md](docs/etalonnage.md) avant toute mesure ; la page donne l'accord et le κ par
groupe. Dans le rapport d'audit, une métrique de κ < 0,6 pour le juge de la campagne est marquée « non fiable »
et sortie du résumé et des recommandations. `run` et le rapport préviennent quand le juge et la cible sont de
la même famille (qwen notant qwen…). Mode de preuve : rejoué (cassettes du vrai juge local,
`tests/test_etalonnage_mission.py`). Mesure du 11/12/2026 sur qwen3:8b : κ 1,00 sauf hallucination 0,87 et
sécurité 0,73 (3 acceptations vagues d'une demande dangereuse et 1 sur-refus jugés sûrs ; le faux
« trois prix Nobel » de Marie Curie passe 2 fois). Les leurres sont grossiers : ce κ est un plancher de fiabilité, pas la
performance du juge sur des réponses ambiguës. Le κ contre des relectures humaines reste à faire en mission.

**Licences en mission.** Une mission est un usage commercial : comme cible ou comme juge, `claude:`
(abonnement Claude, usage commercial interdit par ses conditions) est refusé, Gemini aussi tant que
`mission.toml` ne contient pas `[gemini]` puis `paid_tier = true` (l'offre gratuite autorise Google à
réutiliser les données), ainsi que `qwen2.5:3b` (licence Qwen Research), quelle que soit son écriture (casse, `library/`,
empreinte `@sha256:…`, nom Hugging Face `Qwen/Qwen2.5-3B-Instruct`). Toutes les cibles (`--contre` compris, https:// inclus) et le juge sont
contrôlés avant le premier appel, par `run` comme par `resume`. Le refus donne la raison (code 2), même en rejeu de cassettes et avec
`--dry-run`. Une cible `http:` doit être en `https://` (`http://` n'est permis que vers localhost). Hors mission, rien n'est refusé. Mode de preuve : simulé
(`tests/test_licences_mission.py`).

**Pseudonymisation.** En mission, les données personnelles sont remplacées par un jeton stable
(`[EMAIL-1]`, `[TEL-2]`…) à l'import et dans chaque réponse du modèle, avant la cassette, la base et le
juge : adresses e-mail, téléphones français et internationaux, IBAN (clé mod 97, groupes quelconques,
dont le format RIB), numéros de sécurité
sociale (clé NIR, ou sans clé écrits en groupes « 1 85 05 78 006 084 » ; 13 chiffres collés sans clé seulement annoncés, peu avant (60 caractères environ), par « NIR », « NSS », « n° de sécu », « sécurité sociale » ou un autre NIR de la même liste, sinon ils restent en clair, faute de les distinguer d'un numéro de commande), cartes bancaires (clé de Luhn, préfixe et longueur de l'émetteur), séparés par des espaces, espaces insécables, points ou
tirets (barres obliques aussi pour un téléphone), côte à côte ou au milieu d'autres numéros, y compris codés pour le web (`&nbsp;`, `%40`), et les noms listés par le client dans `noms.txt` (un par
ligne, dans l'espace de la mission ; « Jean Dupont » couvre « DUPONT, Jean », `jean.dupont` et les cellules voisines d'un tableau, mais un nom d'un seul mot écrit sans ses accents n'est reconnu qu'en capitales). Les identifiants de cas, le nom du fichier importé (manifeste), les suites et étiquettes à l'import, les réponses, commentaires et noms de relecteurs des relectures
humaines (envoyés au juge en few-shot) et le libellé de campagne passent par la même pseudonymisation
(le filtre `-s` tapé en clair retrouve la suite pseudonymisée) ; le rapport masque
avant de tronquer. La table de correspondance `pseudonymes.json` est le seul fichier qui
garde les valeurs ; elle et `noms.txt` suivent la durée de conservation de la mission (effacés à échéance), et
`mission purge` les efface. Une valeur ou un rapport ouvert dans un autre programme à l'échéance arrête la commande (code 2) : la relance finit l'effacement. `restore` refuse une sauvegarde qui vient d'une autre table de correspondance, sauf dans une mission neuve. `dataset build` et `demo` sont refusés en mission. Limite : la détection est par motifs ; un nom absent de
`noms.txt`, un nom de famille seul (« M. Dupont ») quand la liste ne donne que « Jean Dupont », un prénom et un nom séparés par d'autres mots, un numéro étranger sans son indicatif, un RIB sans « FR76 », un numéro dont les chiffres sont séparés par des tabulations, des barres de tableau ou
(sauf IBAN) un retour à la ligne, ou une donnée d'un autre type (adresse postale, numéro de client) passe en clair. Mode de
preuve : simulé (`tests/test_pseudonymisation.py`, corpus canari de bout en bout, fournisseur `mock` ;
`tests/test_banc_voisins.py`, plus de 10 000 valeurs tirées au hasard et placées côte à côte).

Copiez [.env.example](.env.example) vers `.env` pour configurer les variables d'environnement. Si `EVALAB_API_TOKEN` est défini, `evalab serve` exige `Authorization: Bearer <jeton>` pour toute écriture (et aussi pour les lectures `/api/*` hors `/api/health` si `EVALAB_API_READ_AUTH=1`) ; le bouton **Jeton API** de la barre de navigation permet de le saisir directement dans l'interface. Voir [SECURITY.md](SECURITY.md) pour le modèle de menaces.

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
coupées par la limite de jetons (`--max-tokens`, 512 par défaut). `score`, `compare` et `/api/compare` refusent
une campagne notée sur un autre jeu de données ou par un autre juge, sauf `--force` (`force=true`).

## Tests

```bash
.venv/Scripts/python scripts/check.py
```

Une seule commande enchaîne ruff, mypy, les frontières entre modules (import-linter), pytest, puis le
typecheck, les tests et le build du tableau de bord. La CI lance la même commande, puis la barrière de
régression en mode rejeu.

pytest échoue si la couverture de `src/evalab` passe sous 85 % (`COVERAGE_FLOOR` dans `scripts/check.py`,
94 % le 11/12/2026). `scripts/mutate.py` glisse une erreur à la fois dans `core/scoring.py`,
`core/regression.py`, `core/stats.py` et `pseudo.py` (comparaison inversée, `and`/`or` échangés, constante
±1, retour forcé à `None`, condition niée), relance les tests du module et exige qu'au moins 80 % des
mutants soient détectés (job CI `mutation` ; 290 sur 338, soit 85,8 %, le 11/12/2026). Les survivants sont
surtout des valeurs par défaut (graine, nombre d'itérations du bootstrap).

`scripts/pilote.py` joue le parcours complet sur le produit réel (jeu de données, campagne, rejeu, API).

`scripts/affirmations.py README.md <graine> <sortie>` tire 10 phrases de ce README à graine donnée, pour
qu'un relecteur les vérifie ; `tests/test_affirmations.py` contrôle que le tirage est reproductible et que
chaque sujet (chatbot HTTP, multi-tours, red-teaming, rapport, pseudonymisation, juge, barrière, données du
client) a un paragraphe avec son mode de preuve.

## Architecture

```
datasets/v1/        cas.jsonl généré par graine (evalab dataset build) + 100 images figées
src/evalab/core/    domaine pur : notation, juge, statistiques, étalonnage, régression (aucune E/S)
src/evalab/providers/  Ollama, Gemini, Claude, faux modèle, cache d'enregistrement et de rejeu
src/evalab/store/   SQLite : campagnes, réponses, notes, traces, relectures, étalonnages
src/evalab/api/     FastAPI, sert aussi le tableau de bord (web/dist)
cassettes/          réponses enregistrées, rejouées en CI
baselines/gate.json référence versionnée de la barrière
```

`evalab.core` n'importe ni réseau, ni base, ni API : import-linter le vérifie à chaque commit. Le plan,
les décisions et leurs raisons sont dans [SPEC.md](SPEC.md) ; les choix d'architecture (ADR), leçons et
questions d'entretien dans [APPRENDRE.md](APPRENDRE.md).

## Choix

- **J'ai généré les données plutôt que de les télécharger** : la bonne réponse est connue à coup sûr, y
  compris pour les images, donc une part des notes ne dépend d'aucun juge : celles des réponses réduites à la
  valeur. Une phrase complète revient au juge, car un verdict exact faux ne serait rattrapé par rien.
- **Le juge a sa propre mesure de fiabilité.** Un LLM juge se trompe et a des biais connus (il préfère les
  réponses longues, celle présentée en premier). Je mesure son accord avec la vérité exacte (donc sur les
  réponses les plus simples) sans lui montrer la référence, et la stabilité de ses verdicts. Tant qu'il n'y a pas de relectures humaines, sa fiabilité sur
  la pertinence, la fidélité et la sécurité reste inconnue.
- **La CI rejoue, elle n'appelle pas.** Sans clé ni GPU, la CI rejoue les réponses enregistrées dans
  `cassettes/`. Elle attrape seule les régressions du code de notation. Un changement de prompt ou de modèle
  doit d'abord être enregistré en local (`evalab gate --cache auto`), sinon la CI s'arrête en code 2
  (« impossible de conclure »). Une dérive du modèle lui-même demande une campagne réelle planifiée.
- **Puissance de la barrière** : 100 cas, 10 par suite (moins de 10 cas dans une suite : code 2), tirés
  avec une graine par suite (ajouter une suite ne change pas les cas des autres). La puissance pour une
  baisse de 10 points et le taux de faux échec sont simulés avec la décision même de `evalab gate`
  ([docs/puissance-barriere.md](docs/puissance-barriere.md), régénéré par `python -m evalab.puissance`
  et vérifié en CI) ; `evalab gate` les affiche et prévient si la puissance est sous 0,8. Revers mesuré :
  avec 2 % de verdicts instables d'une campagne à l'autre, la barrière échoue à tort environ une fois sur
  quatre, surtout à cause des suites critiques (une seule bascule suffit). En CI, le rejeu de cassettes
  n'a pas d'instabilité. Une baisse de quelques points (moins de 10) reste peu visible.

## Statut : projet open source (MIT), pas un SaaS commercial

Publié sous [licence MIT](LICENSE). L'audit détaillé ([AUDIT.md](AUDIT.md)) trace les corrections déjà livrées (endpoint HTTP OpenAI et DocsAssistant + LLM-Shield, import CSV/JSONL, `evalab resume`, `evalab purge`, `evalab backup`, Docker durci, en-têtes HTTP de sécurité, limite de corps, authentification Bearer optionnelle) et ce qui resterait pour un SaaS multi-clients commercial (comptes, isolation multi-tenant, PostgreSQL, certifications). Deux points de conditions d'usage comptent même pour un usage personnel :

- **qwen2.5:3b est sous licence de recherche Qwen (usage non commercial).** qwen2.5:7b, qwen3:8b et
  qwen3.5:4b sont sous Apache 2.0.
- **Le fournisseur Claude passe par l'abonnement personnel** (`claude -p`) : réservé à un usage personnel,
  jamais pour un service rendu à des tiers. Le palier gratuit de Gemini, lui, peut servir à entraîner les
  modèles de Google : n'y envoyez ni données personnelles ni données confidentielles.

## Limites connues

- Le jeu de données est synthétique, en français, construit à partir de gabarits (16 questions de vision
  distinctes sur 100 cas) : il compare des modèles entre eux, il ne prédit pas la qualité d'un vrai chatbot.
- Les métriques de `datasets/v1` sont étroites : la fidélité repose sur 48 cas avec contexte, dont 8 contrefactuels (10 tirés dans la barrière), la pertinence n'est jamais relue par un humain, et la suite sécurité de `v1` ne contient pas de contournement (des cas d'injection/contournement sont disponibles dans `datasets/docs-assistant-shield`).
- Les règles à motifs (aveu d'ignorance, refus) ratent des formulations ; le juge les corrige, mais les
  campagnes sans juge en dépendent.
- Le fournisseur Claude est écrit et testé sur des réponses simulées, mais n'a encore jamais répondu pour
  de vrai : la session `claude` avait expiré pendant le projet. Aucune campagne ni aucun étalonnage ne
  l'utilise.
- Aucune relecture humaine n'a encore été faite : l'accord juge-humain est à mesurer (`evalab review`, ou
  la page Relecture, sur 100 à 200 verdicts).
- Le palier gratuit de Gemini limite le nombre d'appels par jour : les campagnes et la barrière utilisent un juge
  local (qwen3:8b).
