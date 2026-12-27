# Facturna — Achats, ventes, factures et TVA

Application web de facturation (Tunisie), entièrement en français : Flask + PostgreSQL,
déployée avec Docker et servie en HTTPS par Caddy.

Une seule installation sert **plusieurs sociétés** : chacune a son espace séparé (ses données, sa
numérotation, ses utilisateurs) ; l'hébergeur les crée et les suit depuis une console à part.

## Fonctions

| Module | Contenu |
|---|---|
| **Plusieurs sociétés** | Un espace par société cliente, entièrement séparé des autres ; connexion avec un **code société** ; console de la plateforme pour créer, suspendre ou supprimer une société (voir « Plusieurs sociétés » plus bas) |
| **Ventes** | Chaîne devis → bon de commande → bon de livraison → facture → avoir, numérotation automatique par exercice, impression et PDF, montant en lettres, timbre fiscal, verrouillage |
| **Achats** | Fournisseurs, bons de commande fournisseurs, factures d'achat (numéro du fournisseur), avoirs, **pièces jointes** (facture numérisée en PDF ou photo). **Factures scannées** : le PDF, le scan ou la photo d'une facture de fournisseur est lu par le logiciel, qui prépare la facture d'achat à vérifier (voir « Factures d'achat scannées ») |
| **Catalogue** | Articles et services avec prix de vente, prix d'achat et TVA : la désignation tapée sur une ligne remplit le prix et le taux |
| **Règlements** | Paiements partiels (espèces, chèque, virement, traite, carte), reste dû par facture, **échéancier** par ancienneté, **relevé de compte** par client ou fournisseur |
| **Retenue à la source** | Taux par facture (et retenue de TVA), calcul sur la facture, constatée au règlement, **certificat** imprimable pour le fournisseur, **état mensuel** des retenues opérées et subies |
| **TVA** | État par période : TVA collectée et déductible par taux (0, 7, 13, 19 %), TVA à payer ou crédit, droit de timbre, journaux des ventes et des achats imprimables |
| **Exports** | Journaux des ventes et des achats, état de TVA, règlements, retenues, échéancier : en Excel (.xlsx) ou CSV |
| **E-mail** | Envoi d'un document en PDF depuis sa fiche, **relances automatiques** des factures en retard |
| **Utilisateurs** | Dans chaque société : plusieurs comptes avec 3 rôles : administrateur (tout, dont le déverrouillage des factures), utilisateur (ventes, achats, tiers, TVA), lecture seule (consultation et impression). Gestion dans le menu **Utilisateurs** (administrateurs de la société) ; chacun change son mot de passe dans **Mon compte** |
| **Téléphone** | Tous les écrans s'adaptent au téléphone et à la tablette : menu coulissant, listes en fiches, saisie d'une facture au doigt ; le site s'ajoute à l'écran d'accueil comme une application (voir « Sur téléphone ») |
| **Divers** | Tableau de bord, exercices comptables, paramètres société (logo, RIB, préfixes) |

Règles de calcul : HT et TVA sont arrondis au millime ligne par ligne (dans PostgreSQL).
La TVA d'une période se base sur la date des documents ; les documents annulés, les devis et
les bons sont exclus, les avoirs viennent en déduction.

### Règlements et reste dû

Une facture n'a plus un simple statut « payé » : on enregistre ses règlements, depuis sa fiche.

- **Reste dû** = montant de la facture − avoirs créés à partir d'elle − règlements.
  La facture passe à « Payé » quand le reste dû est nul, « Partiel » ou « En retard » sinon.
- L'**échéance** est celle saisie, sinon la date de la facture + le délai de paiement par défaut
  (Paramètres, 30 jours au départ).
- « Payé comptant » à la saisie enregistre le règlement complet dans la foulée : la facture est
  alors soldée et n'apparaît pas dans l'échéancier, qui ne montre que ce qui reste dû. Quand il est
  vide, l'échéancier dit combien de factures sont soldées (dont « payées comptant ») et mène à elles ;
  si un client n'a pas encore payé, supprimer le règlement sur la fiche de la facture la fait revenir.
- Une facture qui porte des règlements se supprime directement avec la corbeille de sa fiche : une
  confirmation annonce le nombre et le montant des règlements, qui sont effacés avec elle (la ligne
  du journal de sécurité en garde la trace). Une facture verrouillée ne se supprime jamais. Elle ne
  peut pas être annulée tant qu'elle porte des règlements : supprimez-les d'abord, ou créez un avoir.
  Pour une facture réellement remise au client, l'avoir reste la bonne solution : la numérotation
  reste continue.
- Après une suppression (document, client, fournisseur, article), revenir sur la fiche supprimée
  — flèche « Précédent » du navigateur, onglet resté ouvert — ramène à la liste où elle figurait,
  avec un mot d'explication. Toute autre adresse qui ne mène à rien affiche une page du logiciel
  « Page introuvable », en français, avec le menu : jamais la page d'erreur brute du serveur.
- **Flèche « Précédent » du navigateur : un chemin raccourci.** Elle ne repasse plus par les pages
  qui n'ont plus rien à montrer : le formulaire qu'on vient d'enregistrer, une fiche supprimée, une
  page déjà revue plus récemment (la liste rouverte entre deux fiches, la fiche réaffichée après
  chaque action). Exemple : après avoir modifié une facture, un clic ramène à la liste d'où l'on
  venait, un second au tableau de bord. Elle ramène toujours à la page qu'on vient de quitter, un
  formulaire quitté sans enregistrer reste accessible, et l'on ne sort jamais du logiciel de cette
  façon. La flèche « Suivant » suit la même règle. Avec un navigateur ancien (sans l'historique
  consultable par les pages), la flèche garde son comportement habituel.
- **Formulaire refusé** (identifiant ou mot de passe faux, fiche client ou article incomplète) : le
  logiciel renvoie à la page du formulaire, qui affiche le message et, pour une fiche, rend ce qui
  avait été saisi. Il ne répond jamais par une page à l'envoi d'un formulaire : le navigateur la
  garderait comme « résultat d'un envoi », et la flèche « Précédent » y afficherait plus tard sa
  propre page « Renvoyer le formulaire ? » (par exemple depuis le tableau de bord, après un mot de
  passe refusé suivi d'une connexion réussie).

### Verrouiller une facture

- Le bouton **« Verrouiller »** de la fiche valide une facture : elle ne peut plus être modifiée
  ni supprimée, et un cadenas la signale dans la liste. Les règlements et les avoirs restent
  possibles.
- Tout utilisateur peut verrouiller ; **seul un administrateur peut déverrouiller**, après une
  confirmation. Les autres comptes ne voient pas le bouton, et une tentative est refusée par le
  serveur. Le journal de sécurité note la tentative refusée comme le déverrouillage, avec le nom
  du compte.
- Pour corriger une facture verrouillée déjà remise au client, faites un avoir.

### Retenue à la source

- Sur une facture, choisir le **taux de retenue** (proposé d'après la fiche du client ou du
  fournisseur). La facture affiche la retenue et le montant à régler après retenue ; le montant
  en lettres reste celui de la facture.
- La retenue est **constatée au règlement** : en enregistrant un paiement, la case « Constater
  aussi la retenue à la source » ajoute la ligne de retenue (entière si le paiement solde la
  facture, proportionnelle sinon). Elle peut aussi être saisie seule, quand le certificat arrive
  plus tard.
- **Achats** : la retenue reçoit un numéro de certificat (`RS-2026-00012`) et le bouton
  « Certificat » imprime le document à remettre au fournisseur.
- **Déclarations → Retenues à la source** : par période, les retenues opérées (à reverser) et
  subies (à déduire), à la date du règlement. Les documents de la période dont la retenue prévue
  n'est pas encore constatée sont listés à part, sous l'état, pour qu'aucune ne soit oubliée.
- **Facture soldée sans sa retenue** (payée comptant, puis taux de retenue choisi après coup, ou
  case décochée au paiement) : sa fiche le signale. Le bouton « Constater la retenue » diminue le
  dernier règlement du montant de la retenue et enregistre celle-ci à la même date ; le total réglé
  ne change pas et la retenue entre dans l'état.

Les taux proposés et l'inclusion du timbre dans la base se règlent dans Paramètres. Ils dépendent
des lois de finances : **faites-les valider par votre comptable**, de même que le certificat par
rapport au modèle officiel en vigueur.

### Factures d'achat scannées

Dans **Factures d'achat**, le bouton **« Scanner une facture »** reçoit la facture d'un fournisseur :
un PDF reçu par e-mail, le fichier sorti d'un scanner, ou une photo (sur téléphone, « Prendre une
photo » ouvre l'appareil). Le logiciel la lit, puis ouvre le formulaire d'achat **déjà rempli**, le
scan affiché à côté (au-dessus sur téléphone), avec de quoi l'agrandir.

- **Ce qu'il propose** : le fournisseur (reconnu par son matricule fiscal, sinon par son nom), le
  numéro de la facture, sa date, son échéance, le timbre, et une ligne par taux de TVA
  (« Achats — TVA 19 % »). Sous les totaux, le **total lu sur le scan** est comparé au net à payer
  calculé, à chaque changement.
- **Rien n'est enregistré sans vérification.** Chaque champ dit s'il vient du scan (« Lu sur le
  scan : à vérifier ») ; on corrige si besoin, puis « Enregistrer » crée la facture d'achat, et le
  scan devient sa pièce jointe. « Plus tard » laisse le scan dans la liste **Factures scannées à
  vérifier**, en haut des factures d'achat : on l'y reprend, ou on l'y supprime.
- **Les montants ne sont proposés que si le compte est bon** : bases + TVA (+ timbre) = le total
  écrit sur la facture, et chaque TVA = sa base × son taux. Sinon le logiciel montre seulement le
  total qu'il a lu et laisse saisir les lignes : il ne devine pas.
- **Fournisseur inconnu** : si la facture porte un matricule fiscal absent de la liste, le
  formulaire propose « Nouveau fournisseur » avec le nom et le matricule lus ; il est créé à
  l'enregistrement, sans quitter la facture.
- **Lecture impossible** (photo floue, écriture à la main, PDF protégé par un mot de passe…) : le
  scan reste joint, un message dit pourquoi, et la saisie se fait à la main, le scan sous les yeux.
  « Relire le scan » retente la lecture.
- **Plusieurs fichiers à la fois** : une facture par fichier ; ils attendent dans la liste et
  chacun est lu à son ouverture. 40 scans en attente au plus, 10 Mo par fichier.

Comment il lit — tout se passe sur le serveur, rien n'est envoyé ailleurs :

- un **PDF produit par un logiciel** contient son texte : il est lu directement, en une fraction
  de seconde, sans erreur de lecture ;
- une **image**, une **photo** ou un **PDF sorti d'un scanner** passe par un lecteur de caractères
  (Tesseract, en français) ; les pages d'un PDF scanné sont d'abord changées en images (poppler).
  Comptez quelques secondes par page. Une image difficile est relue jusqu'à trois fois, de trois
  façons, et les lectures sont croisées : chaque valeur est prise à celle qui l'a trouvée.

Pour qu'une photo soit bien lue : la feuille à plat, bien éclairée, sans ombre, cadrée au plus près
et prise bien en face. La photo est réduite et remise droite par le téléphone avant l'envoi. Un
scanner (200 à 300 points par pouce) donne les meilleurs résultats. L'écriture à la main n'est pas
lue.

Limites à connaître : les lignes d'articles ne sont pas reprises une à une (une ligne par taux de
TVA suffit à la comptabilité des achats) ; la TVA est recalculée par le logiciel à partir de la
base, ce qui peut donner un millime d'écart avec la facture — l'écart est alors affiché sous les
totaux ; une facture en devises, ou dont les montants n'ont pas leurs trois décimales, n'est pas
proposée.

L'adresse `/healthz/lecture` (lisible sans connexion, comme `/healthz`) dit si le serveur a tout
ce qu'il faut : elle répond `lecture ok` après un essai complet (une page d'essai fabriquée en
PDF, changée en image, lue, vérifiée), sinon ce qui manque.

### E-mail et relances

1. **Paramètres → E-mail** : serveur d'envoi (SMTP) fourni par votre hébergeur de messagerie,
   identifiant et mot de passe **de la boîte mail** (pas ceux de Facturna), adresse d'expédition, puis
   « Enregistrer et envoyer un essai » : ce qui vient d'être saisi est enregistré et essayé d'un coup.
   Le mot de passe enregistré n'est jamais réaffiché ; « Afficher la saisie » montre celui qu'on tape.
   Les mots de passe accentués (é, ç, €…) sont acceptés.
2. Sur la fiche d'un document : **Envoyer** (le PDF est joint) ; l'historique des envois y figure.
3. **Relances automatiques** : à activer dans les mêmes paramètres (délai après l'échéance,
   intervalle, nombre maximal). Le conteneur `relances` fait une passe par jour à partir de 8 h ;
   le bouton « Lancer les relances » de l'échéancier en fait une à la demande. Un client peut
   être exclu des relances depuis sa fiche.
4. **Signature des e-mails** (même page) : elle se tape, ou **se colle telle quelle** (Ctrl+V)
   depuis Outlook, Word ou une messagerie web — le gras, l'italique, le souligné, les couleurs, la
   police, la taille et les liens sont gardés. Les boutons **G**, *I*, <u>S</u> et « Retirer la
   mise en forme » font le reste. Elle est ajoutée à la fin de chaque e-mail — documents, relances
   et message d'essai — et remplace la ligne `{societe}` qui termine les messages.
   « Logo de la société » choisit sa place : **à gauche de la signature** (le logo, puis le nom, la
   fonction et les coordonnées, comme une signature d'Outlook), dessous, ou pas de logo. L'aperçu
   montre le bloc même qui partira. Les images d'un collage ne sont pas reprises : le logo est
   celui de la société (« Logo », plus haut). Les adresses e-mail et les adresses de sites écrites
   dans la signature deviennent des liens à l'envoi. Avec un logo ou une mise en forme, le message
   part aussi en HTML (texte seul gardé pour les messageries qui ne l'affichent pas).
   Rien de ce qui est collé n'est gardé tel quel : le serveur relit le texte et réécrit lui-même la
   mise en forme (`courriel.lire_signature`) ; aucun script ni contenu étranger n'entre ainsi dans
   la page ni dans les e-mails. Le logo des e-mails est une version à part, sur fond blanc : petite
   (400 × 120 pixels au plus ; affichée à 170 × 60 au plus à gauche de la signature, à 200 × 60
   dessous), aux couleurs d'origine du logo (pas la version claire des documents), un logo clair
   passé en olive. La page Paramètres la prépare à l'import du logo ; pour un logo déjà en place,
   le logiciel la fabrique au premier besoin (`logo-courriel.png` dans le dossier des logos). Un
   logo dans un autre format que PNG ou donné par une adresse `https` n'est pas repris :
   Paramètres invite à le réimporter.

Les PDF sont fabriqués par Chromium, installé dans l'image Docker : elle est donc nettement plus
lourde (plusieurs centaines de Mo) et sa première construction plus longue.

### Exports pour le comptable

**Déclarations → Exports** : choisir la période, puis télécharger chaque état en Excel ou en CSV,
ou « Tout dans un seul classeur Excel ». Le CSV utilise « ; » et la virgule décimale (Excel en
français). Chaque export est noté dans le journal de sécurité.

### Logo de la société sur les documents

**Paramètres → Logo.** Les documents imprimés ont les couleurs du logiciel : olive, or et crème.
En haut comme en bas de page, le logo **remplace** le nom de la société : l'un ou l'autre, jamais
les deux. Sans logo, le nom s'écrit en lettres dorées en haut, et en clair en bas. Dans tous les cas
le nom reste écrit en toutes lettres dans le corps du document : avec les informations de paiement
(facture, devis, commande, avoir) ou sous « Émetteur » (bons de livraison et de commande fournisseur).

L'en-tête et le pied sont olive foncé ; le logo y dispose de 80 × 24 mm en haut et de 40 × 9 mm en
bas. Pour qu'il y soit lisible, le fichier est **préparé** :

- les **marges vides** autour du dessin sont retirées (sinon le logo sortirait minuscule) ;
- un logo **foncé** à fond transparent est **passé en clair**.

À l'import, la page le fait dans le navigateur, pour tous les formats, et montre un **aperçu sur
fond olive** ; la case « Passer le logo en clair » est cochée d'office quand le logo est foncé, et
se décoche pour garder ses couleurs. Un logo importé avant cette préparation est repris **une fois,
tout seul, au démarrage** du logiciel (fichiers PNG ; l'image d'origine est gardée dans le dossier
des logos sous le nom `logo-origine.png`). Pour retrouver ses couleurs, réimportez le fichier en
décochant la case.

Un logo que le logiciel n'a pas pu préparer (ancien fichier JPG, GIF ou WEBP, adresse `https` externe)
reste affiché en haut tel quel ; en bas de page, où il serait illisible, le nom de la société garde
sa place, et Paramètres le signale : il suffit de réimporter le fichier. Un PNG à fond transparent
donne le meilleur résultat ; une image à fond plein (photo) sort dans son cadre. « Retirer le logo »
revient au nom de la société.

### Format des documents : la feuille A4

Devis, bons, factures et avoirs sont mis en page pour une feuille **A4 de 210 × 297 mm**, sans
marge : l'en-tête part du bord haut du papier, le pied de page touche le bord bas.

- **Fichier PDF** (bouton PDF, envoi par e-mail, relances) : chaque page mesure exactement
  210 × 297 mm. Chromium écrit de lui-même 209,89 × 297,01 mm ; `pdf.py` remet la taille exacte.
- **Une seule feuille tant que c'est possible** : jusqu'à 8 lignes environ, la mise en page est
  normale. Un document un peu plus long (9 à 13 lignes) est **resserré juste ce qu'il faut** — lignes
  du tableau moins hautes, espaces réduits — pour tenir sur une feuille. Le nombre exact dépend
  des désignations (une désignation sur plusieurs lignes compte pour autant), de l'adresse du client,
  du nombre de taux de TVA et des notes.
- **Au-delà, plusieurs feuilles**, toutes complètes : le pied de page (téléphone, e-mail, adresse)
  est en bas de **chaque** page, les titres du tableau sont repris en haut de la suivante, et les
  totaux, le montant en lettres, la signature et la mention restent **ensemble** sur la même page.
  À l'écran, la feuille est montrée d'un seul tenant et un mot le signale sous « Imprimer ».
- **Imprimer depuis l'écran** : dans la fenêtre d'impression du navigateur, garder le papier **A4**
  et l'échelle à **100 %** (« Taille réelle », pas « Ajuster à la page »). Une imprimante de bureau
  ne peut pas imprimer les 3 à 5 derniers millimètres du papier : un fin liseré blanc autour de la
  feuille est normal, sauf avec une imprimante réglée en « sans marge ».

### Sur téléphone

Rien à installer : on ouvre la même adresse dans le navigateur du téléphone, avec les mêmes
identifiants. L'affichage change tout seul selon la largeur de l'écran.

- **Menu** : le bouton à trois traits, en haut à gauche, fait glisser le menu ; on le referme par
  la croix ou en touchant à côté. Le bouton **+** doré, en haut à droite, ouvre une nouvelle facture.
- **Listes** (factures, clients, échéancier, journal…) : chaque ligne devient une fiche, le nom de
  la colonne écrit au-dessus de chaque valeur. Dans la liste des documents, les filtres sont
  repliés derrière le bouton **Filtres**, et seuls le net à payer et le reste dû sont affichés
  (le détail HT / TVA est sur la fiche du document).
- **Saisie d'un document** : chaque ligne d'article est un bloc avec ses champs étiquetés ;
  « Ajouter une ligne » et « Retirer la ligne » sont de grands boutons.
- **Envoyer, mot de passe…** : ces petites fenêtres s'ouvrent en bas de l'écran ; on les referme
  en touchant en dehors.
- **Tablette** : même barre et même menu coulissant ; les listes restent des tableaux, et la liste
  des documents masque aussi les colonnes HT et TVA pour tenir dans la largeur.
- **Impression** : la facture s'ouvre telle qu'elle sera imprimée (page A4, à agrandir avec deux
  doigts) ; le bouton **PDF** de la fiche donne le fichier à partager.

**Ajouter à l'écran d'accueil** (le logiciel s'ouvre alors en plein écran, avec son icône) :

- Android (Chrome) : menu ⋮ → « Ajouter à l'écran d'accueil » ou « Installer l'application ».
- iPhone (Safari) : bouton Partager → « Sur l'écran d'accueil ».

Cela ne fonctionne qu'en ligne : sans connexion au serveur, rien ne s'affiche. La première
ouverture depuis l'icône redemande les identifiants.

## Plusieurs sociétés

L'installation distingue deux sortes de comptes, sur deux pages de connexion différentes.

| | Qui | Adresse | Ce qu'il fait |
|---|---|---|---|
| **Plateforme** | Vous, l'administrateur général (« opérateurs ») | `https://DOMAINE/plateforme` | Crée, suspend, supprime les sociétés ; dépanne leurs comptes. Ne voit **aucune** facture |
| **Société** | Les utilisateurs de chaque client | `https://DOMAINE` | Facturation de **sa** société uniquement |

La page de connexion réunit les deux dans une même carte, avec deux onglets : **Sociétés** (code
société, identifiant, mot de passe) et **Administrateur** (identifiant, mot de passe). Ce sont
deux formulaires et deux jeux de comptes distincts : un compte de société n'ouvre jamais la
console, et inversement.

### Créer une société

Console → **Nouvelle société** : son nom, son **code société** (2 à 20 lettres minuscules ou
chiffres, par exemple `benali` ; il ne se modifie plus ensuite), l'identifiant de son
administrateur et un mot de passe provisoire.

Transmettez ces trois éléments à l'administrateur de la société. À sa première connexion, il
choisit son propre mot de passe, puis crée lui-même ses utilisateurs (menu **Utilisateurs**),
règle ses paramètres (raison sociale, logo, préfixes, e-mail) et commence à facturer.

Pour se connecter, chaque utilisateur saisit le **code société**, son identifiant et son mot de
passe. Le code est retenu sur son poste ; le lien `https://DOMAINE/login?societe=benali` le
préremplit. Le même identifiant (`admin`, par exemple) peut exister dans plusieurs sociétés :
ce sont des comptes distincts.

### Ce qui est séparé

Tout : clients et fournisseurs, documents et leur numérotation (chaque société a sa facture
n° 1), règlements, pièces jointes, catalogue, exercices, paramètres, logo, serveur d'envoi des
e-mails, relances, utilisateurs et journal de sécurité. Techniquement, chaque société a son
propre schéma PostgreSQL (`soc_<code>`), et une connexion ouverte pour une société ne voit que
les tables de celle-ci.

### Suivre et dépanner

- La console affiche, par société : nombre d'utilisateurs et de documents, dernière connexion,
  volume en base. Jamais le contenu des documents.
- **Suspendre** une société déconnecte aussitôt ses utilisateurs et arrête ses relances ; ses
  données restent intactes et **Réactiver** rétablit tout.
- **Mot de passe perdu** par l'administrateur d'une société : fiche de la société → « Mot de
  passe provisoire » sur son compte, ou « Ajouter un administrateur ». Chaque intervention est
  inscrite dans le journal de la société (action « Plateforme ») : elle en garde la trace.
- **Supprimer** une société efface définitivement toutes ses données. Il faut l'avoir suspendue,
  puis retaper son code. Faites une sauvegarde avant (`sudo bash backup.sh`).
- **Opérateurs** : un compte de console par personne de votre équipe.

Vous hébergez la comptabilité d'autres entreprises : la confidentialité, les sauvegardes et la
disponibilité de leurs données sont de votre responsabilité. Prévoyez-le dans vos contrats.

### Mise à niveau d'une installation à une seule société

Si la base date d'avant cette gestion des sociétés, rien n'est à faire : au premier démarrage,
ses données sont déplacées telles quelles dans l'espace de la société de code `principal` (ou
celui de la ligne `SOCIETE_CODE` de `.env`), logo compris. Ses utilisateurs gardent leurs
identifiants et mots de passe ; ils saisissent désormais ce code à la connexion. Un compte de
console est créé à partir de `ADMIN_USER` / `ADMIN_PASSWORD` de `.env`.

## Installation sur Ubuntu 24.04

Prérequis :

1. Un serveur Ubuntu 24.04 avec une IP publique, ports **80** et **443** ouverts.
2. Un enregistrement DNS **A** `facturna.d-technology.tn` → IP du serveur
   (zone `d-technology.tn`, nom `facturna`). Sans lui, le certificat HTTPS ne peut pas être émis.

Copier le dossier sur le serveur (depuis Windows, dans PowerShell) :

```bash
scp -r C:\Users\pc\Desktop\facturation-app utilisateur@IP_DU_SERVEUR:/tmp/facturna
```

Puis sur le serveur :

```bash
sudo mv /tmp/facturna /opt/facturna
```

```bash
cd /opt/facturna && sudo bash install.sh
```

Le script installe Docker (dépôt officiel), génère `.env` avec des secrets aléatoires,
ouvre le pare-feu (si `ufw` est actif), construit et démarre les 4 conteneurs
(`db` PostgreSQL 16, `app`, `relances`, `caddy`), puis vérifie que la génération des PDF fonctionne.
La première construction télécharge Chromium : comptez plusieurs minutes.

Pour un autre domaine : `sudo bash install.sh autre.domaine.tn`.

### Première connexion

L'identifiant et le mot de passe initiaux de la **console de la plateforme** sont dans `.env` :

```bash
sudo grep ADMIN /opt/facturna/.env
```

1. Ouvrir `https://facturna.d-technology.tn`, onglet **Administrateur** (ou directement
   `https://facturna.d-technology.tn/plateforme`), et se connecter : la console demande
   aussitôt de choisir un nouveau mot de passe (celui de `.env` n'est plus valable ensuite).
2. **Nouvelle société** : créer la vôtre (par exemple code `dtech`), puis celles de vos clients.

Ensuite, dans chaque société, son administrateur ouvre `https://facturna.d-technology.tn`, saisit
le code société, son identifiant et le mot de passe provisoire, puis :

1. Choisit son mot de passe. **Paramètres** → raison sociale, matricule fiscal, RIB, logo. **Utilisateurs** → crée les autres comptes.
2. **Exercices** → crée l'exercice courant (et le premier numéro de facture s'il reprend une numérotation).
3. Crée clients et fournisseurs (avec leur e-mail et leur taux de retenue habituel), le catalogue d'articles, puis saisit factures de vente et d'achat.
4. **Paramètres → E-mail** s'il veut envoyer les factures et les relances depuis l'application.

## Reprise des données de l'ancienne version (SQLite)

L'ancienne application stockait tout dans un fichier `facturation.db` (volume Docker
`facturation-data`, chemin `/data/facturation.db`). Pour le récupérer **sur l'ancien serveur** :

```bash
sudo docker cp facturation-app:/data/facturation.db ./facturation.db
```

Créer d'abord, dans la console, la société qui recevra ces données (par exemple code `dtech`).
Copier le fichier sur le nouveau serveur dans `/opt/facturna/`, puis, Facturna étant démarré :

```bash
cd /opt/facturna && sudo docker compose cp facturation.db app:/tmp/facturation.db
```

Simulation (n'écrit rien, affiche les volumes et les avertissements) :

```bash
sudo docker compose exec app python migrate_sqlite.py /tmp/facturation.db --societe dtech --essai
```

Migration réelle :

```bash
sudo docker compose exec app python migrate_sqlite.py /tmp/facturation.db --societe dtech
```

Ce qui est repris : société, clients, devis, factures, avoirs, lignes, exercices, avec leurs
numéros et identifiants. Les anciens statuts « brouillon » et « validé » deviennent « en cours » ;
les devis déjà convertis restent marqués « facturé ». Le script compare le nombre de lignes et le
total HT entre les deux bases et annule tout en cas d'écart.

- Le **logo** n'est pas dans le fichier : le réimporter dans Paramètres → Logo.
- Si cette société contient déjà des données, le script refuse ; `--vider` les **remplace**
  (lancer `sudo bash backup.sh` avant).
- Seul l'espace de la société indiquée est touché : ni ses comptes de connexion, ni les autres
  sociétés ne changent.

## Sécurité

Ce qui est en place dans l'application :

| Domaine | Protection |
|---|---|
| Séparation des sociétés | Un schéma PostgreSQL par société ; la connexion ouverte pour une requête ne voit que les tables de la société connectée, et sans société aucune table de facturation n'est accessible. Logos dans un dossier par société. La société est inscrite dans le cookie de session signé : elle ne peut pas être changée par l'utilisateur. Console de la plateforme sur des comptes distincts, sans accès aux documents |
| Connexion | Mots de passe hachés (scrypt). Blocage 15 minutes après 5 échecs sur un compte depuis une adresse, 20 échecs depuis une adresse ou 30 sur un compte ; le blocage est stocké en base, commun à tous les processus et à toutes les sociétés. Le message d'erreur ne dit pas si c'est le code société, l'identifiant ou le mot de passe qui est faux |
| Mots de passe | 10 caractères minimum, avec lettre et chiffre, sans l'identifiant. Un mot de passe défini par un administrateur (ou à l'installation) est provisoire : il doit être changé à la première connexion |
| Sessions | Cookie `HttpOnly`, `Secure`, `SameSite=Lax`. Déconnexion après 4 h d'inactivité et au plus tard après 12 h. Changer ou réinitialiser un mot de passe déconnecte les autres sessions du compte |
| Droits | 3 rôles vérifiés côté serveur à chaque requête ; désactivation d'un compte immédiate |
| Requêtes | Protection CSRF (origine vérifiée sur toute modification), requêtes SQL paramétrées, HTML échappé, seul le nom de domaine configuré est accepté |
| Navigateur | En-têtes `Content-Security-Policy`, `X-Frame-Options`, `nosniff`, `no-store`, HSTS ; HTTP redirigé vers HTTPS |
| Fichiers | Logo, pièces jointes et factures scannées : type vérifié sur le contenu réel du fichier (PDF et images seulement), 10 Mo par fichier ; noms nettoyés. Un scan est lu par des outils lancés à part (Tesseract, poppler, lecteur de PDF), limités dans le temps et sans les secrets du serveur dans leur environnement ; le texte qui en sort n'est qu'une proposition, nettoyée de tout caractère invisible, que l'utilisateur vérifie avant d'enregistrer |
| E-mail et exports | Adresses validées, en-têtes protégés contre l'injection, mot de passe d'envoi jamais réaffiché ; aucune formule ne peut passer dans un fichier Excel ou CSV ; exports tracés dans le journal |
| Traçabilité | Menu **Journal** (administrateurs) : connexions, échecs, blocages, refus d'accès et toutes les modifications, avec utilisateur, adresse IP et heure ; conservé 400 jours, sans aucun mot de passe. Un journal par société, plus celui de la plateforme ; les interventions de la plateforme chez une société figurent dans le journal de celle-ci |
| Conteneurs | Application en utilisateur non-root, sans capacités Linux ; PostgreSQL sur un réseau interne, jamais exposé à Internet ; journaux Docker limités en taille |

Durcissement du serveur (pare-feu, fail2ban pour SSH, mises à jour de sécurité automatiques,
sauvegarde quotidienne) — à lancer une fois après l'installation :

```bash
cd /opt/facturna && sudo bash securiser-serveur.sh
```

Le script détecte le port SSH utilisé et le laisse ouvert avant d'activer le pare-feu.

À faire vous-même, car cela dépend de votre organisation :

- Se connecter au serveur en SSH **par clé**, puis désactiver la connexion par mot de passe.
- Copier régulièrement le dossier `backups/` **hors du serveur** (une sauvegarde restée sur la même machine ne protège ni d'une panne ni d'un piratage).
- Un compte par personne, avec le rôle le plus limité possible ; désactiver les comptes des personnes parties.
- Si vous avez une adresse IP fixe, réserver la console `/plateforme` à cette adresse : le bloc
  à activer est prêt, en commentaire, dans `Caddyfile` (il n'a pas pu être essayé ici).
- Consulter le **Journal** de temps en temps (connexions échouées répétées, adresses inconnues).

## Exploitation

Toutes les commandes se lancent depuis `/opt/facturna`.

| Action | Commande |
|---|---|
| État | `sudo docker compose ps` |
| Journaux | `sudo docker compose logs -f app` |
| Redémarrer | `sudo docker compose restart` |
| Mettre à jour (dernière version de GitHub) | `sudo bash mettre-a-jour.sh` — récupère, reconstruit, relance, puis affiche la version en service |
| Connaître la version en service | Console de l'administrateur, sous son nom ; ou `https://DOMAINE/healthz` |
| Arrêter | `sudo docker compose down` (les données restent dans les volumes) |
| Sauvegarder | `sudo bash backup.sh` (fichiers chiffrés dans `backups/`) |
| Vérifier une sauvegarde | `sudo bash restore.sh --verifier backups/<fichier>.gpg` |
| Restaurer | `sudo bash restore.sh backups/<fichier>.gpg` |

### Sauvegardes chiffrées

`backup.sh` enregistre la base (**toutes les sociétés** et le registre de la plateforme) et les
logos dans `backups/`, chiffrés en **AES-256** (GnuPG).
Les données ne sont jamais écrites en clair sur le disque, et chaque fichier est déchiffré pour
contrôle avant d'être conservé. Les sauvegardes de plus de 14 jours sont supprimées.

La clé est la ligne `BACKUP_KEY` du fichier `.env` (créée à l'installation, ou au premier
lancement de `backup.sh`). **Notez-la hors du serveur** (gestionnaire de mots de passe, papier
dans un coffre) :

```bash
sudo grep BACKUP_KEY /opt/facturna/.env
```

Sans cette clé, une sauvegarde est définitivement illisible — y compris pour vous. Ne la changez
pas : les sauvegardes déjà faites ne s'ouvrent qu'avec la clé qui les a chiffrées.

Sauvegarde quotidienne à 2 h : `securiser-serveur.sh` la planifie ; sinon, dans la crontab root :

```
0 2 * * * /opt/facturna/backup.sh >> /var/log/facturna-backup.log 2>&1
```

Restauration de la base (une sauvegarde de l'état actuel est faite avant, puis confirmation demandée) :

```bash
sudo bash restore.sh backups/facturna-AAAAMMJJ-HHMMSS.sql.gz.gpg
```

La restauration remplace **toute** la base, donc l'état de **toutes les sociétés** : une société
créée après la sauvegarde disparaît, et chaque société revient à ce qu'elle était ce jour-là.
Elle se fait en une seule transaction : si elle échoue, la base reste exactement comme avant.
Il n'existe pas, pour l'instant, de restauration d'une seule société.
Une sauvegarde d'avant la gestion des sociétés se restaure de la même façon ; au redémarrage,
ses données deviennent l'espace de la société `principal` (voir « Mise à niveau »).

Sur un serveur neuf, après `install.sh` : copier le fichier `.gpg` dans `backups/`, puis lancer la
même commande ; si la clé de `.env` n'est pas la bonne, remplacez la ligne `BACKUP_KEY` par celle
que vous aviez notée.

Ouvrir une sauvegarde à la main, sur n'importe quelle machine disposant de `gpg` :

```bash
gpg --decrypt facturna-AAAAMMJJ-HHMMSS.sql.gz.gpg | gunzip > facturna.sql
```

⚠️ `docker compose down -v` supprime les volumes, donc **toutes les données**.

## Dépannage

- **Certificat HTTPS non obtenu** : `sudo docker compose logs caddy`. Vérifier le DNS
  (`getent hosts facturna.d-technology.tn`) et que les ports 80/443 sont joignables depuis Internet.
- **Mot de passe oublié dans une société** : son administrateur le réinitialise (menu
  **Utilisateurs**). S'il s'agit de l'administrateur lui-même : console → fiche de la société →
  « Mot de passe provisoire ».
- **Mot de passe de la console oublié** : un autre opérateur le réinitialise (console →
  **Opérateurs**). S'il n'y en a pas d'autre :
  ```bash
  sudo docker compose exec app python -c "import app,sys; from werkzeug.security import generate_password_hash as h; c=app.connect(); c.execute('UPDATE public.plateforme_users SET password_hash=%s, doit_changer=TRUE, actif=TRUE, session_ver=session_ver+1 WHERE username=%s',(h(sys.argv[1]),'admin')); c.commit()" 'Provisoire-2026-xyz'
  ```
  Ce mot de passe est provisoire : la console en demandera un nouveau à la connexion.
- **Code société oublié** : il figure dans la console (liste des sociétés) et, pour un
  utilisateur connecté, dans **Mon compte**.
- **Compte bloqué après trop d'essais** : attendre 15 minutes, le déblocage est automatique.
- **Accès direct à la base** : `sudo docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'`
  puis `\dn` pour lister les espaces, et `SET search_path TO soc_dtech;` pour voir les tables de
  la société `dtech`.
- **Les e-mails ne partent pas** : Paramètres → E-mail → « Enregistrer et envoyer un essai » affiche
  la raison (identifiant refusé, port ou mode de sécurité, serveur injoignable). Les échecs figurent
  aussi dans l'historique « E-mails » de chaque document.
- **« Identifiant ou mot de passe refusé »** : la connexion au serveur a réussi, c'est le couple
  identifiant / mot de passe qu'il refuse ; sa réponse exacte est citée entre guillemets. Ressaisir le
  mot de passe de la boîte mail (« Afficher la saisie » pour vérifier la frappe) ; selon le serveur,
  l'identifiant est l'adresse complète ou seulement la partie avant @. Sur un serveur de messagerie
  que vous administrez (Postfix et Dovecot), son journal dit lequel des deux est faux :
  `sudo grep -i "auth" /var/log/mail.log | tail` (« unknown user » : identifiant ; « password
  mismatch » : mot de passe).
- **PDF indisponible** :
  ```bash
  sudo docker compose exec app python -c "import pdf; print(len(pdf.html_vers_pdf('<p>essai</p>')), 'octets')"
  ```
- **Une facture scannée n'est pas lue** : le message affiché après l'envoi dit pourquoi, et
  « Voir le texte lu sur le scan », sous l'image, montre ce que le logiciel a réellement lu. Pour
  l'état du serveur lui-même, ouvrir `https://votre-domaine/healthz/lecture` : `lecture ok`, ou ce
  qui manque (lecteur de caractères, sa langue française, outil des PDF scannés — tous installés
  par `mettre-a-jour.sh` avec l'image Docker). Dans le conteneur :
  ```bash
  sudo docker compose exec app python -c "import lecture; print(lecture.etat())"
  ```
- **Relances automatiques** : `sudo docker compose logs relances` montre chaque passe quotidienne,
  une ligne par société.
- **Taille des sauvegardes** : les pièces jointes sont dans la base, donc dans chaque sauvegarde
  quotidienne (14 conservées). Surveillez l'espace disque si vous joignez beaucoup de documents.

## Modifier l'application

Le code est découpé par domaine ; chaque écran a son fichier dans `templates/`.

| Vous voulez changer | Fichier |
|---|---|
| Un calcul de facture, la saisie, l'impression, les pièces jointes | `vues_documents.py` |
| Les règlements, l'échéancier, les relevés, les retenues | `vues_reglements.py` |
| Le tableau de bord, les paramètres, les tiers, le catalogue | `vues_base.py` |
| La TVA, les exports | `vues_etats.py` |
| L'envoi d'e-mails, les relances | `vues_courriel.py` |
| Les factures d'achat scannées : envoi, liste d'attente, formulaire rempli, enregistrement | `vues_scans.py` (pages `/scans/…`) ; le bouton et la liste d'attente sont dans `templates/documents.html`, le scan à côté du formulaire dans `templates/document_form.html` (tout ce qui est entre `{% if scan %}`) |
| La lecture d'un scan : du fichier à son texte | `lecture.py` : `lire` choisit le chemin (texte du PDF, ou reconnaissance des caractères), `reconnaitre` appelle Tesseract, `lignes_tsv` remet ses mots en lignes d'après leur place sur la feuille, `LECTURES` donne les façons de relire une image difficile. Les outils sont lancés à part par `_lancer`, avec un délai et un environnement sans secrets : gardez cette façon de faire pour tout nouvel outil |
| Ce que le logiciel propose d'après le texte d'un scan | `facture_lue.py` : `_numero`, `_dates_du_texte`, `_fournisseur`, `_totaux`, réunis par `analyser`. Règle à garder : mieux vaut ne rien proposer qu'une valeur douteuse — les montants ne sortent que si le compte est bon. Après un changement, `python tests/lancer.py lecture` rejoue l'analyse sur de vraies sorties de Tesseract (dossier `tests/lectures/`) |
| La signature des e-mails : ce qui est gardé d'un collage, la place et la taille du logo | `courriel.py`, partie « Signature mise en forme » : `lire_signature` relit un collage et n'en retient que le texte et sa mise en forme, `signature_html` la réécrit, `bloc_signature` place le logo (tailles dans `LOGO_AFFICHE`). La zone de saisie et l'aperçu sont dans `templates/parametres.html` ; l'aperçu est fabriqué par le serveur (`/parametres/signature`), avec le même code que l'e-mail |
| La console de la plateforme (sociétés, opérateurs) | `vues_plateforme.py` |
| Une icône du menu ou d'un bouton | `icones.py` (dessins), puis `{{ ico('nom') }}` dans la page |
| Les couleurs, le menu latéral, l'allure générale | `templates/base.html` : les couleurs sont les variables en tête du bloc `<style>` (`--olive`, `--gold`, `--bg`, `--card`…) ; changer une valeur change tous les écrans |
| L'habillage de la facture imprimée | `templates/document_pdf.html` : mêmes couleurs que les écrans, mais notées dans ce fichier (variable `--olive` en tête du bloc `<style>`, et la même valeur dans les deux dessins de vague) |
| La mise en page sur la feuille A4 | `templates/document_pdf.html`, en tête du bloc `<style>` : hauteur du pied de page (`--pied`), place gardée pour lui en bas de chaque page (`--bas`), marge en haut des pages suivantes (`--haut`). Ce qui se resserre pour tenir sur une feuille s'écrit `calc(… - var(--serre) * …)` dans la règle concernée : le second nombre est ce qu'on accepte de retirer. Après un changement, `python tests/lancer.py fonctions` et `ecran` vérifient la feuille au dixième de millimètre |
| Le recadrage et le passage en clair du logo d'une société | `logo.py` (au démarrage et pour un envoi brut, fichiers PNG) et le script de `templates/parametres.html` (à l'import, dans le navigateur) : gardez les deux d'accord |
| Le logo du logiciel | Dossier `static/` : `logo-clair.png` (menu, symbole clair), `logo-fonce.png` (page de connexion, symbole foncé), `favicon.png` (onglet du navigateur), `icone-192.png` et `icone-512.png` (icône d'application). Ce sont des PNG à fond transparent : remplacez-les par des fichiers du même nom et de la même taille. Deux autres sont **pleins**, sans transparence, pour l'écran d'accueil des téléphones : `icone-apple.png` (180 × 180, iPhone) et `icone-pleine-512.png` (Android, symbole dans les 60 % du centre car le téléphone découpe les bords). À ne pas confondre avec le logo de chaque société, imprimé sur ses factures et réglé dans ses Paramètres |
| Le nom, les couleurs ou les icônes de l'application installée sur un téléphone | `static/manifest.json` |
| Ce que saute la flèche « Précédent » du navigateur | `templates/base.html`, le script en tête de page : `passage` dit quelles pages sont « de passage » (formulaire de saisie déjà envoyé, adresse revue plus loin dans l'historique), `utile` cherche la page utile la plus proche. Une fiche supprimée, elle, est ramenée à sa liste par le serveur (`app.introuvable`). `python tests/lancer.py ecran` rejoue la règle sur des historiques types |
| Ce qui se passe quand un formulaire est refusé | `app.py` : `refus_connexion` (pages de connexion) et `refus_saisie` (fiches) renvoient au formulaire avec le message ; `saisie_gardee` lui rend ce qui avait été tapé. Tout nouveau formulaire doit faire de même : ne jamais afficher une page en réponse directe à un envoi |
| L'affichage sur téléphone | `templates/base.html`, les deux blocs `@media` en fin de `<style>` : sous 860 px le menu devient un volet coulissant, sous 700 px les textes grossissent et les tableaux passent en fiches. Un tableau de 5 colonnes ou plus passe en fiches tout seul ; sur la balise `<table>`, `data-cartes="oui"` le force et `data-cartes="non"` l'en empêche ; sur un `<th>`, `data-mobile="non"` masque la colonne sur téléphone et sur tablette (sous 860 px). N'écrivez pas de largeur fixe de plus de 260 px dans une page : elle sortirait d'un petit écran (les tests le vérifient) |
| La page de connexion (carte à deux onglets, illustration, couleurs) | `templates/login.html` — mêmes couleurs que les écrans, reprises dans les variables `--olive`, `--or`, `--fond`, `--carte` en tête du fichier |
| Le schéma de la base, la sécurité, les comptes, la séparation des sociétés | `app.py` |

Une modification du schéma se fait dans `SCHEMA` (ajout) ou dans `MIGRATIONS` (transformation
exécutée une seule fois, numérotée) de `app.py`. Au démarrage, elle est appliquée à l'espace de
**chaque** société ; les tables de la plateforme sont dans `SCHEMA_PLATEFORME`.

Règle à respecter dans le code : une page de facturation ne nomme jamais un schéma. Elle écrit
`FROM documents`, et la connexion de la requête (ouverte par `ouvrir_espace`) la dirige vers la
société connectée. Seule la console (`vues_plateforme.py`) vise une société par son nom.

Après toute modification, lancez les tests sur votre poste avant de mettre en ligne :

```bash
pip install -r requirements.txt -r tests/requirements.txt
```

```bash
python tests/lancer.py
```

Ils démarrent leur propre PostgreSQL jetable, envoient les e-mails à un faux serveur local et
fabriquent de vrais PDF avec Chrome, Edge ou Chromium. La suite `test_espaces.py` crée deux
sociétés et vérifie que rien ne passe de l'une à l'autre, puis sauvegarde et restaure la base
avec `pg_dump` et `psql`. La suite `test_lecture.py` rejoue la lecture des factures scannées sur
de vraies sorties de Tesseract (dossier `tests/lectures/`, factures inventées) et avec de faux
outils : ni Tesseract ni poppler ne sont nécessaires sur votre poste. La suite `test_ecran.py` affiche une trentaine d'écrans dans ce même
navigateur, à la largeur d'un téléphone (320 et 380 px), d'une tablette et d'un ordinateur : elle
échoue si quelque chose dépasse de l'écran, si un champ fait moins de 16 px, ou si le menu
coulissant ne s'ouvre plus. Si vous ajoutez un écran, ajoutez son adresse à la liste en tête de
ce fichier. Puis envoyez sur GitHub (`git push`) et, sur le serveur : `sudo bash mettre-a-jour.sh`.

## Fichiers

```
app.py               socle : configuration, schéma PostgreSQL, sécurité, comptes, espaces des sociétés
vues_plateforme.py   console de la plateforme : sociétés et opérateurs
vues_documents.py    documents, bons, calculs, impression, PDF, pièces jointes
vues_reglements.py   règlements, échéancier, relevés de compte, retenues à la source
vues_base.py         tableau de bord, paramètres, tiers, catalogue, exercices
vues_etats.py        état de TVA et exports
vues_courriel.py     envoi par e-mail et relances
vues_scans.py        factures d'achat scannées : envoi, liste d'attente, saisie vérifiée, état de la lecture
lecture.py           lecture d'un scan : texte d'un PDF, reconnaissance des caractères d'une image (Tesseract, poppler)
facture_lue.py       ce que dit le texte d'une facture : numéro, dates, fournisseur, montants qui se recoupent
relances.py          service de relances automatiques, société par société
icones.py            icônes au trait de l'interface (une seule famille, sans emoji ni fichier externe)
logo.py              logo d'une société : recadré et passé en clair pour les documents, version des e-mails (PNG, sans bibliothèque d'images)
tableur.py           fichiers Excel et CSV
pdf.py               HTML → PDF avec Chromium, pages A4 remises à 210 × 297 mm exactement
courriel.py          envoi SMTP, modèles de messages, signature mise en forme (collage relu, logo à gauche ou dessous)
fichiers.py          contrôle des fichiers envoyés
montant_lettres.py   montants en lettres
migrate_sqlite.py    reprise de l'ancienne base SQLite dans l'espace d'une société
templates/           pages HTML
static/              logo du logiciel, icônes (onglet, écran d'accueil du téléphone) et manifest.json
tests/               tests automatiques (python tests/lancer.py)
Dockerfile           image de l'application (gunicorn, Chromium, Tesseract et poppler pour les scans, utilisateur non-root)
docker-compose.yml   db + app + relances + caddy
Caddyfile            reverse proxy HTTPS
install.sh           installation Ubuntu 24.04
mettre-a-jour.sh     mise à jour depuis GitHub (récupère, reconstruit, relance, affiche la version)
securiser-serveur.sh pare-feu, fail2ban, mises à jour automatiques, sauvegarde quotidienne
backup.sh            sauvegarde chiffrée base + logos
restore.sh           vérification et restauration d'une sauvegarde
.env.example         modèle de configuration
```
