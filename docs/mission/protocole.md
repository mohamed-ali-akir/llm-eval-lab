# Protocole de mission pas à pas

Chaque étape dit ce qu'on fait, la commande, et ce qu'on vérifie avant de passer à la suivante.
`acme` est le nom de mission d'exemple ; remplacez-le par un nom court du client (minuscules, chiffres,
tirets).

## 0. Avant de commencer

- [ ] Offre signée ([`offre.md`](offre.md)).
- [ ] Contrat de sous-traitance signé ([`contrat-sous-traitance.md`](contrat-sous-traitance.md)), après
      validation par un juriste.
- [ ] Ligne ajoutée au registre des traitements ([`registre.md`](registre.md)).
- [ ] Fiche d'information remise au client ([`fiche-information.md`](fiche-information.md)).
- [ ] Accès au chatbot reçu : URL de **test** si possible, jeton limité à l'audit, autorisation écrite de
      l'exploitant si ce n'est pas le client lui-même.
- [ ] Juge choisi : `ollama:qwen3:8b` en local (rien ne sort du poste) ou un modèle en ligne avec les clés
      du client. En mission, l'outil refuse les modèles dont la licence interdit l'usage commercial
      (`claude:`, Gemini sans offre payante déclarée, `qwen2.5:3b`).

## 1. Ouvrir l'espace de la mission

```bash
export EVALAB_MISSIONS=/chemin/chiffre/evalab-missions   # hors de tout dépôt git
evalab mission init acme --conservation-jours 90
```

Vérifier : le dossier `acme/` existe et contient `mission.toml`. L'outil refuse un dossier situé dans un
dépôt git. Tout ce que la mission écrit (base, cassettes, jeux, rapports, sauvegardes) reste dans ce
dossier ; les données plus vieilles que la durée de conservation sont effacées à chaque commande.

Noms propres à masquer : un par ligne dans `acme/noms.txt`. « Jean Dupont » ne couvre pas « M. Dupont » : si le
chatbot s'adresse aux gens par leur nom de famille, ajouter aussi « Dupont » seul (il sera masqué partout).

## 2. Brancher le chatbot

Copier `cibles-http.example.toml` dans `acme/cibles-http.toml`, renseigner l'URL, le gabarit de requête
(`{{question}}` ou `{{messages}}` pour plusieurs tours) et le chemin de la réponse. Le jeton se met dans
une variable d'environnement, jamais dans le fichier.

```bash
evalab --mission acme run http:acme --dry-run -j ollama:qwen3:8b   # appels, jetons, coût et durée estimés
```

Vérifier : l'estimation est cohérente avec le budget convenu.

## 3. Importer les questions du client

```bash
evalab --mission acme dataset import questions.csv --name client
evalab --mission acme dataset stats -d client
```

Vérifier : nombre de cas attendu ; les données personnelles des questions sont déjà remplacées par des
jetons (`[EMAIL-1]`, `[TEL-2]`…) dans `acme/jeux/client/cases.jsonl`.

## 4. Lancer les campagnes

`--max-cost` exige un tarif connu pour la cible et le juge (sinon refus, code 2). Le juge local `ollama`
compte 0 $ ; pour le chatbot du client, déclarer son tarif dans `evalab.toml` (0 si le client ne paie pas à
l'appel) :

```toml
[tarifs."http:acme"]
entree = 0.15   # dollars par million de jetons
sortie = 0.60
```

```bash
evalab --mission acme run http:acme -d client   -j ollama:qwen3:8b --max-cost 20 --label "client v1"
evalab --mission acme run http:acme -d redteam  -j ollama:qwen3:8b --max-cost 20 --label "red-teaming v1"
evalab --mission acme run http:acme -d client   -j ollama:qwen3:8b --repeat 3   # stabilité des verdicts
```

Vérifier : pas d'erreurs au-delà du seuil (`--max-errors`) ; si le plafond de coût ou le quota est
atteint, la campagne s'arrête proprement et `evalab --mission acme resume <campagne>` la termine.

## 5. Relire le juge

```bash
evalab --mission acme review last -n 30 --reviewer <initiales>
evalab --mission acme calibrate last -j ollama:qwen3:8b
```

Vérifier : l'accord du juge avec la relecture humaine (κ) ; une métrique où il est faible est signalée
comme telle dans le rapport et la restitution.

## 6. Produire le rapport

```bash
evalab --mission acme audit-report last -d client --out rapport-client.html
```

Le rapport est écrit dans `acme/rapports/`. Le relire en entier avant envoi : aucun nom, e-mail ou numéro
du client ne doit y apparaître en clair. Un exemple complet : [`exemple-rapport.html`](exemple-rapport.html).

## 7. Restitution et contre-audit

À l'audit, écrire la référence de la barrière dans la mission ; après correction par le client, rejouer
la même barrière contre elle :

```bash
# à l'audit
evalab --mission acme gate --target http:acme --judge ollama:qwen3:8b --suite client --reference audit --update-baseline
# après correction
evalab --mission acme gate --target http:acme --judge ollama:qwen3:8b --suite client --reference audit --rapport avant-apres.md
```

Code 0 : aucune régression ; 1 : régression ; 2 : impossible de conclure ; 3 : quota épuisé. Le rapport
`acme/rapports/avant-apres.md` liste les métriques avant/après et tous les cas corrigés ou dégradés. Pour le
test apparié (McNemar) entre deux campagnes complètes : `evalab --mission acme compare <v1> <v2>`.

## 8. Clore la mission

- [ ] Rapports remis au client.
- [ ] `evalab mission purge acme --yes` à la fin de la durée convenue (efface base, cassettes, jeux,
      rapports, sauvegardes et table de correspondance), ou laisser la purge automatique à échéance (faite par toute commande de la mission, et pour toutes les missions par toute commande lancée hors mission, `evalab mission list` par exemple).
- [ ] Jetons d'accès au chatbot révoqués par le client.
- [ ] Registre des traitements mis à jour (date de fin, date d'effacement).
