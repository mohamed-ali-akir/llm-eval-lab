# Registre des traitements : catégorie « sous-traitant » (RGPD, article 30.2)

> **À faire valider par un juriste.** Modèle pré-rempli pour la prestation d'audit de chatbots. Le
> Prestataire tient ce registre en tant que sous-traitant ; chaque mission ajoute une ligne au tableau
> des missions.

## Le sous-traitant

| Champ | Valeur |
|---|---|
| Nom et coordonnées | [nom du prestataire, adresse, e-mail de contact] |
| Représentant (si hors UE) | Sans objet |
| Délégué à la protection des données | [nom ou « non désigné »] |

## Traitement : audit de chatbot pour le compte d'un client

| Champ | Valeur |
|---|---|
| Responsable du traitement | Le client de chaque mission, avec ses coordonnées, celles de son représentant et de son délégué à la protection des données s'il en a un (art. 30.2.a ; tableau ci-dessous) |
| Catégories de traitements effectués | Import des questions du client ; envoi au chatbot du client ; notation automatique des réponses ; relecture humaine d'un échantillon ; rédaction d'un rapport |
| Catégories de données | Données figurant dans les questions et réponses : identité, coordonnées, données bancaires (IBAN, carte), texte libre. Pseudonymisées avant tout stockage. Le numéro de sécurité sociale (NIR) est exclu par contrat (usage encadré : loi Informatique et Libertés, art. 30) ; s'il figure malgré tout dans un fichier, il est remplacé par un jeton à l'import |
| Personnes concernées | Clients, prospects et salariés du client cités dans les questions ou réponses |
| Sous-traitants ultérieurs | Aucun par défaut (juge local) ; le fournisseur du juge en ligne si le client le demande, nommé dans le contrat de la mission |
| Transferts hors UE | Aucun par défaut ; sinon, ceux du fournisseur du juge en ligne, avec leur garantie (décision d'adéquation ou clauses contractuelles types) |
| Durée de conservation | 90 jours par défaut (`evalab mission init --conservation-jours`), effacement automatique à échéance ; effacement complet en fin de mission |
| Mesures de sécurité | Pseudonymisation avant stockage, envoi au juge et rapport ; espace de mission isolé hors dépôt de code ; secrets en variables d'environnement ; HTTPS ; poste chiffré [à préciser] |

## Missions

| Client (responsable) | Coordonnées | Représentant | DPO du client | Contrat du | Début | Durée de conservation | Juge (local / en ligne : fournisseur, pays, base du transfert) | Fin | Effacement confirmé le |
|---|---|---|---|---|---|---|---|---|---|
| [exemple : ACME SAS] | [adresse, e-mail] | [nom, fonction] | [nom, e-mail, ou « non désigné »] | [jj/mm/aaaa] | [jj/mm/aaaa] | 90 j | local (Ollama, qwen3:8b) | [jj/mm/aaaa] | [jj/mm/aaaa] |
