# Modèle de contrat de sous-traitance (RGPD, article 28)

> **À faire valider par un juriste avant toute signature.** Ce modèle est un point de départ rédigé pour
> cette prestation ; il n'est pas un avis juridique et n'a été relu par aucun professionnel du droit.
> Les passages entre crochets sont à compléter.

Entre **[raison sociale du client]**, responsable du traitement (« le Client »),
et **[nom du prestataire]**, sous-traitant (« le Prestataire »).

## 1. Objet

Le Prestataire réalise pour le Client l'audit d'un chatbot décrit dans l'offre du [date]. Pour cela, il
traite pour le compte du Client les données personnelles qui figurent dans les questions fournies par le
Client et dans les réponses du chatbot. Le Prestataire n'agit que sur instruction documentée du Client.

## 2. Description du traitement

| Élément | Contenu |
|---|---|
| Finalité | Mesurer la qualité et la sécurité des réponses du chatbot du Client ; aucune autre finalité |
| Nature des opérations | Import, envoi au chatbot, notation automatique, relecture humaine d'un échantillon, production d'un rapport |
| Catégories de données | Données présentes dans les questions et réponses : noms, e-mails, téléphones, IBAN, numéros de sécurité sociale, numéros de carte, texte libre. Le Client s'engage à ne pas fournir de données sensibles (art. 9) sauf accord écrit préalable |
| Personnes concernées | Clients, prospects ou salariés du Client cités dans les questions ; personnes citées dans les réponses du chatbot |
| Durée | Durée de la mission, puis conservation de [90] jours au plus (article 6) |

## 3. Obligations du Prestataire

Le Prestataire s'engage à :

1. traiter les données uniquement pour la finalité ci-dessus et sur instruction du Client ; informer le
   Client si une instruction lui paraît contraire au RGPD ;
2. garantir la confidentialité : seules les personnes nommément désignées en annexe accèdent aux données,
   et elles sont tenues au secret ;
3. appliquer les mesures de sécurité de l'article 5 ;
4. n'engager aucun sous-traitant ultérieur sans l'autorisation écrite préalable du Client (article 4) ;
5. aider le Client à répondre aux demandes des personnes concernées (accès, rectification, effacement,
   opposition), en retrouvant ou effaçant les données demandées dans l'espace de la mission ;
6. aider le Client pour l'analyse d'impact et la consultation préalable, si elles sont requises ;
7. notifier au Client toute violation de données dans un délai de [48] heures après en avoir pris
   connaissance, avec les informations prévues à l'article 33.3 du RGPD ;
8. mettre à la disposition du Client les informations nécessaires pour démontrer le respect de ces
   obligations et permettre des audits, y compris des inspections, menés par le Client ou un auditeur
   qu'il mandate.

## 4. Sous-traitants ultérieurs

Par défaut, **aucun** : le chatbot est interrogé directement par l'outil, et le juge automatique tourne sur
le poste du Prestataire (modèle local par Ollama). Aucune donnée ne quitte alors ce poste, hormis les
questions envoyées au chatbot du Client lui-même.

Si le Client demande un juge en ligne, le fournisseur de ce modèle devient sous-traitant ultérieur. Il est
alors nommé ici avant tout envoi, avec son pays de traitement et la base du transfert hors UE le cas
échéant :

| Fournisseur | Rôle | Pays | Garanties | Clés utilisées |
|---|---|---|---|---|
| [aucun] | — | — | — | — |

Les clés d'API sont celles du Client quand c'est possible. L'outil refuse en mission les modèles dont la
licence ou les conditions excluent cet usage (offre gratuite de Gemini, qui autorise Google à réutiliser
les données ; abonnement Claude grand public ; `qwen2.5:3b`).

## 5. Sécurité

Mesures appliquées par l'outil et par le Prestataire :

- **Pseudonymisation avant stockage** : e-mails, téléphones, IBAN, numéros de sécurité sociale, cartes
  bancaires et noms fournis par le Client sont remplacés par des jetons stables avant d'être écrits en base,
  envoyés au juge ou cités dans un rapport. La table de correspondance est le seul fichier qui contient les
  valeurs ; elle reste dans l'espace de la mission. Limite : la détection est par motifs, une donnée écrite
  d'une façon inhabituelle peut passer ; le rapport est relu avant envoi.
- **Isolement** : toutes les données d'une mission vivent dans un dossier dédié, hors de tout dépôt de
  code ; l'outil refuse un espace situé dans un dépôt git.
- **Secrets** : les jetons d'accès au chatbot sont lus dans des variables d'environnement, jamais écrits
  dans un fichier de configuration.
- **Poste du Prestataire** : disque chiffré [à préciser], session protégée, mises à jour de sécurité.
- **Transport** : le chatbot est joint en HTTPS ; aucune redirection n'est suivie.

## 6. Durée de conservation et sort des données

Les données sont conservées [90] jours au plus après leur collecte : l'outil efface automatiquement les
campagnes, relectures, fichiers et la table de correspondance plus anciens que cette durée. À la fin de la
mission, ou plus tôt sur demande du Client, le Prestataire efface tout l'espace de la mission
(`evalab mission purge`) et le confirme par écrit. Le rapport d'audit remis au Client ne contient que des
données pseudonymisées ; le Prestataire n'en garde pas de copie au-delà de la même durée.

## 7. Responsabilité et droit applicable

[À rédiger par le juriste : limitation de responsabilité, assurance, droit français, juridiction.]

Fait à [ville], le [date], en deux exemplaires.

Annexe : personnes autorisées à accéder aux données — [noms, fonctions].
