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
| Catégories de données | Données présentes dans les questions et réponses : noms, e-mails, téléphones, IBAN, numéros de carte, texte libre. Le Client s'engage à ne pas fournir de données sensibles (art. 9) ni de numéro de sécurité sociale (NIR), dont l'usage est encadré en France (loi Informatique et Libertés, art. 30 ; décret n° 2019-341) : si ses questions en contiennent malgré tout, l'outil les remplace par un jeton à l'import, et le Client les retire de ses fichiers avant tout nouvel envoi |
| Personnes concernées | Clients, prospects ou salariés du Client cités dans les questions ; personnes citées dans les réponses du chatbot |
| Durée | Durée de la mission, puis conservation de [90] jours au plus (article 7) |

## 3. Obligations du Prestataire

Le Prestataire s'engage à :

1. traiter les données uniquement pour la finalité ci-dessus et sur instruction documentée du Client, y
   compris pour tout transfert vers un pays tiers ou une organisation internationale, sauf obligation
   légale de l'Union ou d'un État membre ; dans ce cas, informer le Client de cette obligation avant le
   traitement, sauf si la loi l'interdit (art. 28.3.a) ; informer le Client si une instruction lui paraît
   contraire au RGPD ;
2. garantir la confidentialité : seules les personnes nommément désignées en annexe accèdent aux données,
   et elles sont tenues au secret ;
3. appliquer les mesures de sécurité de l'article 6 ;
4. n'engager aucun sous-traitant ultérieur sans l'autorisation écrite préalable et spécifique du Client
   (article 4) ;
5. aider le Client à répondre aux demandes des personnes concernées (accès, rectification, effacement,
   opposition), en retrouvant ou effaçant les données demandées dans l'espace de la mission ;
6. aider le Client pour l'analyse d'impact et la consultation préalable, si elles sont requises ;
7. notifier au Client toute violation de données dans un délai de [48] heures après en avoir pris
   connaissance, avec les informations prévues à l'article 33.3 du RGPD ;
8. mettre à la disposition du Client les informations nécessaires pour démontrer le respect de ces
   obligations et permettre des audits, y compris des inspections, menés par le Client ou un auditeur
   qu'il mandate.

## 4. Sous-traitants ultérieurs

Tout sous-traitant ultérieur est soumis, par contrat, aux mêmes obligations de protection des données que
celles du présent contrat, en particulier des garanties suffisantes de sécurité. Le Prestataire demeure
pleinement responsable devant le Client de l'exécution de ces obligations par le sous-traitant ultérieur
(art. 28.4). L'autorisation est **spécifique** (art. 28.2) : chaque sous-traitant ultérieur, y compris
tout ajout ou remplacement, est autorisé nommément et par écrit avant le premier envoi de données ; sans
cet accord écrit, il n'est pas engagé.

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

## 5. Transferts hors de l'Union européenne

Par défaut, aucune donnée n'est transférée hors de l'Union européenne. Si le Client demande un juge en
ligne dont le traitement a lieu hors de l'UE, le transfert n'a lieu que sur instruction écrite du Client
(art. 28.3.a) et sur l'une des bases du chapitre V du RGPD, indiquée dans le tableau de l'article 4 avant
tout envoi : décision d'adéquation (art. 45) couvrant ce fournisseur, ou clauses contractuelles types de la
Commission (art. 46.2.c, module sous-traitant vers sous-traitant) signées avec lui, accompagnées d'une
évaluation de l'impact du transfert [à valider par le juriste]. Sans l'une de ces bases, l'option juge en
ligne n'est pas utilisée.

## 6. Sécurité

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
- **Transport** : en mission, l'outil refuse une cible `http://` (seul `https://` est accepté, hormis un
  chatbot de test sur le poste même, `localhost`) ; aucune redirection n'est suivie.

## 7. Durée de conservation et sort des données

Les données sont conservées [90] jours au plus après leur collecte : l'outil efface automatiquement les
campagnes, relectures, fichiers et la table de correspondance plus anciens que cette durée.

Au terme de la prestation, selon le choix du Client exprimé par écrit (art. 28.3.g) :

- soit le Prestataire **supprime** toutes les données (`evalab mission purge`) ;
- soit il les **restitue** au Client (export de la base et des jeux de la mission), puis les supprime ;

et il détruit les copies existantes, sauf si le droit de l'Union ou d'un État membre exige leur
conservation. Il confirme la suppression par écrit, avec la date. Le rapport d'audit remis au Client ne contient que des
données pseudonymisées ; le Prestataire n'en garde pas de copie au-delà de la même durée.

## 8. Confidentialité et propriété intellectuelle

Le Prestataire garde confidentiels, pendant la mission et [cinq] ans après, le prompt système, les
questions, les réponses du chatbot, les failles constatées et le rapport : il ne les communique à aucun
tiers et ne les réutilise pour aucun autre client. Il ne publie aucune faille du chatbot sans l'accord écrit
du Client.

Le rapport d'audit et ses annexes appartiennent au Client dès leur paiement. L'outil d'évaluation reste la
propriété du Prestataire (publié sous licence MIT) ; ses jeux de questions génériques peuvent être
réutilisés, jamais ceux fournis par le Client.

[À examiner par le juriste : obligations éventuelles du Client au titre du règlement (UE) 2024/1689 sur
l'intelligence artificielle selon l'usage de son chatbot ; l'audit peut y contribuer sans s'y substituer.]

## 9. Responsabilité et droit applicable

[À rédiger par le juriste : limitation de responsabilité, assurance, droit français, juridiction.]

Fait à [ville], le [date], en deux exemplaires.

Annexe : personnes autorisées à accéder aux données — [noms, fonctions].
