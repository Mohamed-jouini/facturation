"""Factures d'achat scannées : analyse du texte, lecture des fichiers, parcours complet dans le logiciel.

- facture_lue : ce que l'analyse tire d'un texte (numéro, dates, fournisseur, montants) — et ce qu'elle refuse de
  proposer quand le compte n'y est pas ;
- lecture : texte d'un PDF, remise en lignes d'une sortie de Tesseract, outils lancés à part. Ni Tesseract ni poppler
  ne sont exigés sur le poste : de faux outils, écrits ici, tiennent leur place et notent comment ils sont appelés ;
- vues_scans : envoi, lecture, formulaire rempli, enregistrement, scan joint, liste d'attente, suppression, droits.

Le dossier lectures/ contient cinq factures d'exemple — inventées — et de vraies sorties de Tesseract 5 (français)
obtenues en les lisant : nettes (comme sorties d'un scanner), en photo penchée et mal éclairée, couchée, tête en bas.
"""
import html
import io
import json
import math
import os
import re
import shutil
import struct
import tempfile
import time
from datetime import date, timedelta

from outils import Banc, doc_id, message, png_essai, post

b = Banc()
A, check = b.A, b.check
import facture_lue as F  # noqa: E402
import fichiers  # noqa: E402
import lecture  # noqa: E402
import pdf  # noqa: E402
import vues_scans  # noqa: E402

ICI = os.path.dirname(os.path.abspath(__file__))
EXEMPLES = os.path.join(ICI, 'lectures')
JOUR = date(2026, 12, 27)                 # « aujourd'hui » pour l'analyse des factures d'exemple, datées de fin 2026
NOTRE_MF, NOTRE_NOM = '1234567A/A/M/000', 'Société Tunisienne de Distribution et de Services Informatiques'
FOURNISSEURS = [
    {'id': 1, 'raison_sociale': 'Fournisseur Beta Électronique et Câblage', 'matricule_fiscal': '1112223C/A/M/000'},
    {'id': 2, 'raison_sociale': 'Comptoir Général des Fournitures du Sahel', 'matricule_fiscal': ''},
    {'id': 3, 'raison_sociale': 'Atlas Informatique & Réseaux', 'matricule_fiscal': '7654321/B/A/M/000'},
    {'id': 5, 'raison_sociale': 'Société Hannibal Services', 'matricule_fiscal': '2468135 P'},
]


def exemple(nom):
    with open(os.path.join(EXEMPLES, nom), encoding='utf-8') as f:
        return f.read()


def analyser(texte, fournisseurs=FOURNISSEURS, **autres):
    return F.analyser(texte, fournisseurs, NOTRE_MF, NOTRE_NOM, [0, 7, 13, 19], aujourd_hui=JOUR, **autres)


def lignes(p):
    """Les lignes proposées, en court : [(description, prix, taux)]."""
    return [(l['description'], l['prix_unitaire'], l['tva']) for l in p['lignes']]


# ═══ 1. Nombres, dates, matricules fiscaux ═══
M = lambda texte: [(v, d) for v, d, _, _ in F.montants(texte)]       # noqa: E731  (millimes, décimales écrites)
check('montant : espace des milliers', M('1 250,000') == [(1250000, 3)] and M('12 345 678,900') == [(12345678900, 3)])
check('montant : point ou virgule des milliers, le dernier signe est la virgule', M('1.250,000') == [(1250000, 3)] and M('1,250.000') == [(1250000, 3)]
      and M('12.345,67') == [(12345670, 2)])
check('montant : un seul signe suivi de trois chiffres = des millimes (1.250 vaut 1 dinar 250)', M('1.250') == [(1250, 3)] and M('237,500') == [(237500, 3)]
      and M('1450.000') == [(1450000, 3)])
check('montant : deux décimales, une, aucune', M('19,00') == [(19000, 2)] and M('2,5') == [(2500, 1)] and M('20') == [(20000, 0)])
check('montant : plus de trois décimales refusé', M('1,23456') == [])
check('montant : deux nombres voisins restent deux nombres', M('2   385,000') == [(2000, 0), (385000, 3)] and M('770,000 250,000') == [(770000, 3), (250000, 3)])
check('montant : quantité collée au prix lue comme des milliers, avec une lecture de rechange', M('2 385,000') == [(2385000, 3)] and F._autres_lectures('2 385,000') == [385000])
sans_montant = M('Tél : 74 000 111 — RIB : 08 000 0001234567890 12 — FB-2026-00917 — 07/12/2026 — B0111222026 — 1112223C/A/M/000')
check("montant : téléphone, RIB, numéro de facture, date, registre et matricule n'ont pas trois décimales", all(d == 0 for _, d in sans_montant), sans_montant)

D = lambda texte: [d.isoformat() for d, _, _ in F.dates(texte)]       # noqa: E731
check('date : jour/mois/année avec /, - ou ., année courte', D('07/12/2026 puis 01-12-2026, 20.12.2026 et 3/1/26') == ['2026-12-07', '2026-12-01', '2026-12-20', '2026-01-03'])
check('date : mois en lettres', D('15 novembre 2026 ; le 1er août 2026 ; 3 févr. 2026 ; 9 Décembre 2026') == ['2026-11-15', '2026-08-01', '2026-02-03', '2026-12-09'])
check('date : année-mois-jour', D('2026-12-01') == ['2026-12-01'])
check('date : jour ou mois impossible refusé', D('31/02/2026 12/13/2026 00/01/2026') == [])
check("date : un montant, un numéro de facture ne sont pas des dates", D('1.250.000 FAC/2026/0456 12,345.678') == [])

check('matricule fiscal : écritures courantes', [m for _, m in F.matricules('MF 1112223C/A/M/000 ; M.F. : 0456789 K/A/M/000 ; 7654321/B/A/M/000 ; 1357913/N/A/C/000 ; 2468135PAM000')]
      == ['1112223C/A/M/000', '0456789K/A/M/000', '7654321B/A/M/000', '1357913N/A/C/000', '2468135P/A/M/000'])
check('matricule fiscal : forme courte, seulement près du mot', [m for _, m in F.matricules('Matricule : 1112223 C\nCode 7654321 B')] == ['1112223C'])
check('matricule fiscal : ce qui sert à comparer', F.cle_matricule('1234567A/A/M/000') == F.cle_matricule('1234567 A') == F.cle_matricule('1234567/A/A/M/000') == 1234567
      and F.cle_matricule('0456789K') == 456789 and F.cle_matricule('abc') is None and F.cle_matricule('') is None and F.cle_matricule(None) is None)
check('texte simplifié : accents, sigles à points, espaces', F.simple('Total  H.T. :\xa0T.V.A.  Échéance') == 'total ht : tva echeance')
check('cases d\'une ligne : séparées par plusieurs espaces', F.cellules('  Total HT      1 250,000   TND ') == ['Total HT', '1 250,000', 'TND'])


# ═══ 2. Montants : proposés seulement si le compte est bon ═══
p = analyser('Total HT   1 250,000\nTVA 19 %   237,500\nTimbre fiscal   1,000\nNet à payer   1 488,500')
check('totaux : hors taxes + TVA + timbre = net à payer', lignes(p) == [('Achats — TVA 19 %', 1250.0, 19)] and p['timbre'] and p['net'] == 1488.5
      and p['ht'] == 1250.0 and p['tva'] == 237.5 and p['compte_bon'], p)
p = analyser('Total HT   1 250,000\nTVA 19 %   237,500\nTimbre fiscal   1,000\nNet à payer   1 499,500')
check('totaux : compte faux → aucune ligne proposée, le total lu est seulement montré', p['lignes'] == [] and not p['compte_bon'] and p['net'] == 1499.5 and not p['timbre'], p)
p = analyser('Total HT 1250\nTVA 19% 237\nNet à payer 1487')
check('totaux : montants sans millimes → rien de proposé', p['lignes'] == [] and p['net'] is None, p)
p = analyser('Article A   100,000   19,000   119,000\nArticle B   1 900,000   361,000   2 261,000\nTotal TTC   2 381,000')
check("totaux : le total d'une ligne d'article n'est jamais pris pour celui de la facture", p['lignes'] == [] and not p['compte_bon'] and p['net'] == 2381.0, p)
p = analyser('Montant total hors taxes   900,000 DT\nTVA (19%)   171,000 DT\nTotal TTC   1 071,000 DT\nTimbre fiscal   1,000 DT\n'
             'Retenue à la source 3 %   - 32,130 DT\nNet à payer   1 039,870 DT')
check('totaux : timbre écrit après le total TTC → ajouté ; net après retenue à la source écarté', lignes(p) == [('Achats — TVA 19 %', 900.0, 19)] and p['timbre'] and p['net'] == 1072.0, p)
p = analyser('Total HT   1 000,000\nTVA 19 %   190,000\nTimbre   1,000\nTotal TTC   1 191,000\nAcompte versé   500,000\nNet à payer   691,000')
check("totaux : net après acompte écarté, c'est le total TTC qui compte", lignes(p) == [('Achats — TVA 19 %', 1000.0, 19)] and p['net'] == 1191.0 and p['timbre'], p)
p = analyser('Total HT   200,000\nTVA 7%   14,000\nTotal TTC   214,000')
check('totaux : facture sans timbre', lignes(p) == [('Achats — TVA 7 %', 200.0, 7)] and not p['timbre'] and p['net'] == 214.0, p)
p = analyser('Taux TVA   Base   Montant TVA\n19 %   1 515,000   287,850\n7 %   505,000   35,350\nTotal HT   2 000,000\nFODEC 1 %   20,000\n'
             'Total TVA   323,200\nDroit de timbre   1,000\nTotal TTC   2 344,200')
check('totaux : deux taux, une ligne par taux, le plus fort d\'abord', lignes(p) == [('Achats — TVA 19 %', 1515.0, 19), ('Achats — TVA 7 %', 505.0, 7)]
      and p['net'] == 2344.2 and p['ht'] == 2020.0 and p['tva'] == 323.2, p)
p = analyser('TVA 19%   100,000   19,000\nTVA 13%   200,000   26,000\nTVA 7%   300,000   21,000\nTimbre   1,000\nTotal TTC   667,000')
check('totaux : trois taux', [(prix, t) for _, prix, t in lignes(p)] == [(100.0, 19), (200.0, 13), (300.0, 7)] and p['net'] == 667.0, p)
p = analyser('Total HT   1 000,000\nFODEC 1 %   10,000\nTVA 19 %   191,900\nTimbre   1,000\nTotal TTC   1 202,900')
check('totaux : FODEC écrit à part → sa propre ligne, au même taux', lignes(p) == [('Achats — TVA 19 %', 1000.0, 19), ('FODEC', 10.0, 19)] and p['net'] == 1202.9, p)
p = analyser('Total   500,000\nTimbre   1,000\nNet à payer   501,000\nTVA non applicable — régime forfaitaire')
check('totaux : facture sans TVA, quand elle le dit', lignes(p) == [('Achats — sans TVA', 500.0, 0)] and p['timbre'] and p['net'] == 501.0, p)
p = analyser('Total   500,000\nTimbre   1,000\nNet à payer   501,000')
check('totaux : sans TVA et sans le dire → rien de proposé', p['lignes'] == [] and p['net'] == 501.0, p)
p = analyser('Total HT   Total remise   Total TVA   Timbre   Total TTC\n3450.000   0.000   655.500   1.000   4106.500')
check('totaux : tableau en largeur, libellés au-dessus des montants', lignes(p) == [('Achats — TVA 19 %', 3450.0, 19)] and p['timbre'] and p['net'] == 4106.5, p)
p = analyser('3450.000   0.000   655.500   1.000   4106.500')
check('totaux : libellés perdus à la lecture, les montants se recoupent quand même', lignes(p) == [('Achats — TVA 19 %', 3450.0, 19)] and p['timbre'] and p['net'] == 4106.5, p)
p = analyser('Câble 2 385,000 19 % 770,000\nTotal HT 770,000\nTVA 19% 146,300\nTimbre 1,000\nNet à payer 917,300')
check('totaux : une quantité collée à un prix ne fausse pas le compte', lignes(p) == [('Achats — TVA 19 %', 770.0, 19)] and p['net'] == 917.3, p)
p = analyser('Total HT 1.250,000\nTVA 19% 237,500\nTimbre 1,000\nNet à payer 1.488,500')
check('totaux : point des milliers', lignes(p) == [('Achats — TVA 19 %', 1250.0, 19)] and p['net'] == 1488.5, p)
p = analyser('Total HT   1 000,000\nTVA 19 %   190,003\nNet à payer   1 190,003')
check('totaux : TVA arrondie ligne à ligne, quelques millimes d\'écart acceptés', lignes(p) == [('Achats — TVA 19 %', 1000.0, 19)] and p['tva'] == 190.003, p)
p = analyser('Total HT   1 000,000\nTVA 19 %   190,900\nNet à payer   1 190,900')
check('totaux : TVA qui ne vaut pas base × taux → rien de proposé', p['lignes'] == [], p)
p = analyser('Total HT   1 000,000\nTVA 18 %   180,000\nNet à payer   1 180,000')
check('totaux : un taux écrit sur la facture est essayé même absent des taux de la société', lignes(p) == [('Achats — TVA 18 %', 1000.0, 18)], p)
p = F.analyser('Total HT   100,000\nTVA 19 %   19,000\nTimbre   0,600\nNet à payer   119,600', [], NOTRE_MF, NOTRE_NOM, [19], timbre=1.0, aujourd_hui=JOUR)
check('totaux : ancien timbre de 0,600', p['timbre'] and p['net'] == 119.6 and p['compte_bon'], p)
p = analyser('')
check('texte vide : rien de trouvé, tout est à saisir', p['trouves'] == [] and p['manques'] == ['le fournisseur', 'le numéro', 'la date', 'les montants']
      and p['numero'] == '' and p['date'] is None and p['tiers_id'] is None and p['lignes'] == [])


# ═══ 3. Numéro de la facture ═══
N = lambda texte: analyser(texte)['numero']       # noqa: E731
trouves = {t: N(t) for t in ('FACTURE N° FB-2026-00917', 'Facture n° : 2026/001842', 'FACTURE N°: 0047', 'Facture N° : HS-2612-031', 'FACTURE FA2600123',
                             'N° Facture : 000123', 'Facture N°   FA-55', 'N° facture   2026-77', 'FACTURE\nN° FB-2026-00917', 'BETA   FACTURE\nNuméro : 12/2026',
                             'Facture\nNuméro   Date   Client\nFAC/2026/0456   01-12-2026   C12', 'N* FB-2026-00917\nDate : 07/12/2026', 'Facture proforma N° 12',
                             'Facture n° 123 du 07/12/2026', 'FACTURE N° 123   Date : 07/12/2026', 'Facture de vente n° FV-9')}
check('numéro : toutes les écritures courantes', list(trouves.values()) == ['FB-2026-00917', '2026/001842', '0047', 'HS-2612-031', 'FA2600123', '000123', 'FA-55', '2026-77',
                                                                            'FB-2026-00917', '12/2026', 'FAC/2026/0456', 'FB-2026-00917', '12', '123', '123', 'FV-9'], trouves)
refuses = {t: N(t) for t in ('Réf.   Désignation   Qté\nCAB-6A   Câble   2', 'Total facture   1 488,500', 'Arrêtée la présente facture à la somme de 12 dinars',
                             'Date facture : 07/12/2026', 'Facturé à : 12 rue du Lac', 'Bon de livraison n° : BL-7731', 'N° client : C0418\nN° TVA : 1234567A',
                             'Adresse de facturation : 5 rue X', 'Commande n° 2026/118', 'Montant de la facture : 1,250', 'Solde de la facture 12')}
check("numéro : ce qui n'en est pas un n'est pas proposé", set(refuses.values()) == {''}, {t: n for t, n in refuses.items() if n})
check('numéro : 40 caractères au plus', len(N('Facture n° ' + 'A1' * 40)) <= 40)


# ═══ 4. Dates ═══
DD = lambda texte: (lambda p: (p['date'] and p['date'].isoformat(), p['echeance'] and p['echeance'].isoformat()))(analyser(texte))       # noqa: E731
check('date : « Date : », « le », « Facture du »', DD('Date : 07/12/2026') == ('2026-12-07', None) and DD('Nabeul, le 03/12/2026') == ('2026-12-03', None)
      and DD('Facture n° 123 du 07/12/2026') == ('2026-12-07', None) and DD('Date : 15 novembre 2026') == ('2026-11-15', None))
check('date : sans libellé, la première de la feuille', DD('07/12/2026\n09/12/2026') == ('2026-12-07', None))
check('date : échéance reconnue à son libellé', DD("Date d'échéance : 15/12/2026") == (None, '2026-12-15')
      and DD('Date de facturation : 20.12.2026\nPayable avant le : 19.01.2027') == ('2026-12-20', '2027-01-19')
      and DD('Échéance : 06/01/2027\nDate : 07/12/2026') == ('2026-12-07', '2027-01-06'))
check('date : livraison, commande, période facturée ignorées', DD('Bon de livraison n° : BL-7731 du 14/11/2026') == (None, None)
      and DD('Commande du 01/12/2026\nLivraison le 03/12/2026') == (None, None)
      and DD('Période du 01/11/2026 au 30/11/2026\nFacture du 02/12/2026') == ('2026-12-02', None))
check("date : une facture n'est pas datée de l'avenir", DD('Date : 07/01/2027') == (None, None) and DD('Date : 29/12/2026') == ('2026-12-29', None))
check('date : une échéance antérieure à la facture est écartée', DD('Échéance : 01/12/2026\nDate : 07/12/2026') == ('2026-12-07', None))
check('date : deux dates sur la même ligne, chacune avec son libellé', DD('Échéance : 06/01/2027 Date : 07/12/2026') == ('2026-12-07', '2027-01-06')
      and DD('Date : 07/12/2026 Échéance : 06/01/2027') == ('2026-12-07', '2027-01-06') and DD('Facture du 07/12/2026, livraison du 05/12/2026') == ('2026-12-07', None))
check('date : tableau « Date | Échéance », les valeurs dessous', DD('Numéro   Date   Échéance\nF12   01-12-2026   31-12-2026') == ('2026-12-01', '2026-12-31'))


# ═══ 5. Fournisseur ═══
T = lambda texte, f=FOURNISSEURS: (lambda p: (p['tiers_id'], p['tiers_par'], p['nouveau']))(analyser(texte, f))       # noqa: E731
check('fournisseur : reconnu par son matricule fiscal, quelle que soit son écriture',
      [T(t)[:2] for t in ('MF : 1112223C/A/M/000', 'M.F. : 1112223 C/A/M/000', 'Matricule fiscal 1112223/C/A/M/000', 'MF 1112223CAM000')] == [(1, 'matricule')] * 4
      and T('Matricule Fiscal : 2468135/P/A/M/000')[:2] == (5, 'matricule'))
check('fournisseur : reconnu par son nom, accents et forme juridique à part', T('Comptoir Général des Fournitures du Sahel SARL')[:2] == (2, 'nom')
      and T('FOURNISSEUR BETA ELECTRONIQUE ET CABLAGE — Sfax')[:2] == (1, 'nom') and T('atlas informatique & reseaux')[:2] == (3, 'nom'))
check('fournisseur : un nom écrit à moitié ne suffit pas', T('Comptoir des Fournitures')[0] is None and T('Atlas Voyages')[0] is None)
check("fournisseur : des mots dispersés sur la feuille ne font pas un nom ; un nom coupé en fin de ligne est reconnu",
      T('Zone industrielle Poudrière 2, 3000 Sfax\nClient : Société Tunisienne de Distribution et de Services',
        FOURNISSEURS + [{'id': 7, 'raison_sociale': 'Sfax Distribution', 'matricule_fiscal': ''}])[0] is None
      and T('3000 Sfax   Société Tunisienne de Distribution', FOURNISSEURS + [{'id': 7, 'raison_sociale': 'Sfax Distribution', 'matricule_fiscal': ''}])[0] is None
      and T('ATLAS INFORMATIQUE &   Facture\nRÉSEAUX\nAvenue de la République, 2000 Le Bardo')[:2] == (3, 'nom')
      and T('Sfax Distribution SARL — route de Tunis', FOURNISSEURS + [{'id': 7, 'raison_sociale': 'Sfax Distribution', 'matricule_fiscal': ''}])[:2] == (7, 'nom'))
check('fournisseur : notre propre matricule (le client de la facture) ne désigne personne', T('MF : 1234567A/A/M/000') == (None, '', None))
check('fournisseur : matricule inconnu → fournisseur à créer, avec ce matricule', T('MF : 9999999Z/A/M/000') == (None, '', {'nom': '', 'matricule': '9999999Z/A/M/000'}))
check("fournisseur : notre matricule mal lu (un ou deux chiffres faux sur une photo) n'est pas pris pour celui d'un inconnu",
      T('MF : 1234587N/A/M/000') == (None, '', None) and T('MF : 1284561A/A/M/000') == (None, '', None)
      and T('MF : 1299561A/A/M/000')[2] == {'nom': '', 'matricule': '1299561A/A/M/000'})
check('fournisseur : nom probable d\'un inconnu pris en haut de la feuille, jamais le nôtre ni un libellé',
      T('FACTURE N° 12\nEts. Ben Exemple — Menuiserie Aluminium\n45 rue de l\'Artisanat, 8000 Nabeul\nMF: 1357913/N/A/C/000\nClient : ' + NOTRE_NOM + '\nMF 1234567A/A/M/000\nTotal HT 12,000')[2]
      == {'nom': 'Ets. Ben Exemple — Menuiserie Aluminium', 'matricule': '1357913N/A/C/000'})
check('fournisseur : sans matricule ni nom plausible, rien à créer', T('Total HT   12,000\nTVA 19 %   2,280')[2] is None)
check("fournisseur inconnu : ni une adresse ni un libellé ne sont pris pour son nom ; une forme juridique lève le doute",
      T("45 rue de l'Artisanat, 8000 Nabeul\nÉtablissements Ben Exemple — Vitrerie du Cap Bon\nMF : 1357913/N/A/C/000")[2]['nom'] == 'Établissements Ben Exemple — Vitrerie du Cap Bon'
      and T('Total HT 12,000\nPrix Malin SARL\nMF : 1357913/N/A/C/000')[2]['nom'] == 'Prix Malin SARL'
      and T('Désignation   Prix\nZone industrielle, route de Tunis km 4\nTotal HT 12,000\nMF : 1357913/N/A/C/000')[2] == {'nom': '', 'matricule': '1357913N/A/C/000'})
doublon = FOURNISSEURS + [{'id': 9, 'raison_sociale': 'Autre fiche du même', 'matricule_fiscal': '1112223 C'}]
check('fournisseur : deux fiches avec le même matricule → aucun choix, et rien à créer', T('MF : 1112223C/A/M/000', doublon) == (None, '', None))
check('fournisseur : deux noms possibles, le plus long l\'emporte', T('Fournisseur Beta Électronique et Câblage', FOURNISSEURS + [{'id': 8, 'raison_sociale': 'Beta', 'matricule_fiscal': ''}])[0] == 1)
check('fournisseur : le matricule l\'emporte sur le nom', T('Atlas Informatique & Réseaux\nMF : 1112223C/A/M/000')[:2] == (1, 'matricule'))


# ═══ 6. Plusieurs lectures de la même image : chaque valeur prise à celle qui l'a trouvée ═══
une = 'FACTURE N° FB-2026-00917\nDate : 07/12/2026\nTotal HT\nTVA 19 %'
deux = 'FACTURE N° FB-2O26-OO917\nTotal HT   1 250,000\nTVA 19 %   237,500\nTimbre fiscal   1,000\nNet à payer   1 488,500\nMF : 1112223C/A/M/000'
trois = 'FACTURE N° FB-2026-00917\nDate : 07/12/2026\nÉchéance : 06/01/2027\nTotal HT   1 250,000\nTVA 19 %   237,500\nNet à payer   1 487,500'
p = analyser(F.SEPARATEUR.join([une, deux]))
check('lectures croisées : numéro et date de la première, montants et fournisseur de la seconde',
      p['numero'] == 'FB-2026-00917' and p['date'] == date(2026, 12, 7) and p['tiers_id'] == 1 and p['net'] == 1488.5 and p['compte_bon'] and p['timbre']
      and p['trouves'] == ['le fournisseur', 'le numéro', 'la date', 'les montants'] and p['manques'] == [], p)
p = analyser(F.SEPARATEUR.join([deux, une, trois]))
check('lectures croisées : la valeur que le plus de lectures donnent', p['numero'] == 'FB-2026-00917' and p['echeance'] == date(2027, 1, 6), p)
check('lectures croisées : deux comptes bons qui diffèrent → celui de la première lecture', p['net'] == 1488.5 and p['timbre'], p)
check('lectures croisées : une seule lecture, même résultat que sans séparateur', analyser(deux) == analyser(deux + F.SEPARATEUR) == analyser(F.SEPARATEUR + deux))


# ═══ 7. Vraies sorties de Tesseract : remise en lignes, puis analyse ═══
def lu(*noms):
    return analyser(F.SEPARATEUR.join('\n'.join(lecture.lignes_tsv(exemple(n))) for n in noms))


def resume(p):
    return (p['numero'], p['date'] and p['date'].isoformat(), p['echeance'] and p['echeance'].isoformat(), p['tiers_id'], p['net'],
            [(prix, t) for _, prix, t in lignes(p)], p['timbre'])


texte = lecture.lignes_tsv(exemple('beta-scan.tsv'))
check('scan net : libellé et montant d\'une même ligne réunis, colonnes séparées', any(re.fullmatch(r'Total HT {3}1 250,000', l) for l in texte)
      and any(re.fullmatch(r'Net à payer \(TND\) {3}1 488,500', l) for l in texte), texte)
check('scan net : une ligne du tableau des articles d\'un seul tenant', any(re.fullmatch(r'CAB-6A {3}Câble réseau catégorie 6A, touret de 305 m {3}2 {3}385,000 {3}19 ?% {3}770,000', l) for l in texte), texte)
check('scan net : en-tête à deux colonnes lu de gauche à droite', any(l.startswith('Fournisseur Beta') and l.endswith('Échéance : 06/01/2027') for l in texte), texte)
check('scan net (facture classique) : tout est trouvé', resume(lu('beta-scan.tsv')) == ('FB-2026-00917', '2026-12-07', '2027-01-06', 1, 1488.5, [(1250.0, 19)], True), resume(lu('beta-scan.tsv')))
check('scan net (deux taux, FODEC, tableaux encadrés) : tout est trouvé', resume(lu('sahel-scan.tsv')) == ('2026/001842', '2026-11-15', '2026-12-15', 2, 2344.2, [(1515.0, 19), (505.0, 7)], True),
      resume(lu('sahel-scan.tsv')))
check('scan net (tableaux en largeur, montants à point) : tout est trouvé', resume(lu('atlas-scan.tsv')) == ('FAC/2026/0456', '2026-12-01', '2026-12-31', 3, 4106.5, [(3450.0, 19)], True),
      resume(lu('atlas-scan.tsv')))
p = lu('artisan-scan.tsv')
check('scan net (machine à écrire, fournisseur inconnu) : tout est trouvé, fournisseur à créer', resume(p) == ('0047', '2026-12-03', None, None, 2622.5, [(2450.0, 7)], True)
      and p['nouveau'] == {'nom': 'Ets. Ben Exemple — Menuiserie Aluminium', 'matricule': '1357913N/A/C/000'}, (resume(p), p['nouveau']))
check('scan net (timbre après le total, retenue à la source) : tout est trouvé', resume(lu('hannibal-scan.tsv')) == ('HS-2612-031', '2026-12-20', '2027-01-19', 5, 1072.0, [(900.0, 19)], True),
      resume(lu('hannibal-scan.tsv')))
p = lu('sahel-sans-finesse.tsv')
check("scan lu sans annoncer sa finesse : Tesseract perd les tableaux encadrés — l'en-tête est trouvé, aucun montant n'est inventé",
      p['numero'] == '2026/001842' and p['date'] == date(2026, 11, 15) and p['lignes'] == [] and not p['compte_bon'], resume(p))
p3, p6, p11 = lu('beta-photo-3.tsv'), lu('beta-photo-6.tsv'), lu('beta-photo-11.tsv')
check('photo penchée, mal éclairée : aucune lecture seule ne donne tout', not p3['compte_bon'] and p3['numero'] == 'FB-2026-00917' and p6['numero'] == '' and p6['compte_bon'], (resume(p3), resume(p6), resume(p11)))
check('photo : lectures croisées, tout est trouvé', resume(lu('beta-photo-3.tsv', 'beta-photo-6.tsv')) == ('FB-2026-00917', '2026-12-07', '2027-01-06', 1, 1488.5, [(1250.0, 19)], True),
      resume(lu('beta-photo-3.tsv', 'beta-photo-6.tsv')))
check('page couchée : remise droite d\'après la place des mots, tout est trouvé', resume(lu('beta-couchee.tsv')) == ('FB-2026-00917', '2026-12-07', '2027-01-06', 1, 1488.5, [(1250.0, 19)], True),
      resume(lu('beta-couchee.tsv')))
confiances = [round(lecture.qualite(exemple(n))) for n in ('beta-envers.tsv', 'beta-photo-3.tsv', 'beta-scan.tsv', 'beta-couchee.tsv')]
check('page tête en bas : confiance très basse, ce qui déclenche une seconde lecture ; photo, scan et page couchée bien au-dessus',
      confiances[0] < 40 < lecture.CONFIANCE_ENDROIT < 70 < min(confiances[1:]) and lecture.qualite('') == 0, confiances)
check('essentiel trouvé ou non : ce qui décide de relire l\'image', lecture.complet(['\n'.join(texte)]) and not lecture.complet(['\n'.join(lecture.lignes_tsv(exemple('beta-photo-3.tsv')))])
      and lecture.complet(['\n'.join(lecture.lignes_tsv(exemple(n))) for n in ('beta-photo-3.tsv', 'beta-photo-6.tsv')]))


# ═══ 8. Remise en lignes : mots placés à la main ═══
def tsv_de(mots, tourner=None, page=(2000, 3000), reduire=1):
    """Sortie « tsv » fabriquée. mots : [(bloc, ligne, x, y, largeur, hauteur, texte)], ou avec la confiance en plus.
    tourner : 90 (page couchée), 180 (tête en bas) ou un angle en degrés (photo penchée) ; reduire : image plus petite."""
    rangees = []
    for n, (bloc, ligne, x, y, l, h, mot, *reste) in enumerate(mots, 1):
        if tourner == 90:
            x, y, l, h = page[1] - y - h, x, h, l
        elif tourner == 180:
            x, y = page[0] - x - l, page[1] - y - h
        elif tourner:
            a, cx, cy = math.radians(tourner), x + l / 2, y + h / 2
            x, y = cx * math.cos(a) - cy * math.sin(a) - l / 2, cx * math.sin(a) + cy * math.cos(a) - h / 2
        rangees.append('\t'.join(str(v) for v in (5, 1, bloc, 1, ligne, n, round(x / reduire), round(y / reduire), round(l / reduire), round(h / reduire),
                                                  reste[0] if reste else 95, mot)))
    return '\n'.join(rangees)


FEUILLE = [(1, 1, 100, 100, 150, 30, 'FACTURE'), (1, 1, 262, 100, 40, 30, 'N°'), (1, 1, 314, 100, 90, 30, 'F-12'),
           (2, 1, 100, 500, 80, 30, 'Total'), (2, 1, 192, 500, 60, 30, 'TTC'),              # le libellé : un bloc
           (3, 1, 900, 502, 16, 30, '1'), (3, 1, 928, 502, 120, 30, '488,500'),              # le montant : un autre bloc, à la même hauteur
           (2, 2, 100, 560, 110, 30, 'Timbre'), (3, 2, 968, 561, 80, 30, '1,000')]
EN_LIGNES = ['FACTURE N° F-12', 'Total TTC   1 488,500', 'Timbre   1,000']
check('lignes : libellé et montant de deux blocs réunis, espace des milliers gardée, colonnes séparées', lecture.lignes_tsv(tsv_de(FEUILLE)) == EN_LIGNES, lecture.lignes_tsv(tsv_de(FEUILLE)))
check('lignes : page couchée', lecture.lignes_tsv(tsv_de(FEUILLE, 90)) == EN_LIGNES, lecture.lignes_tsv(tsv_de(FEUILLE, 90)))
check('lignes : page tête en bas, redressée par Tesseract', lecture.lignes_tsv(tsv_de(FEUILLE, 180)) == EN_LIGNES, lecture.lignes_tsv(tsv_de(FEUILLE, 180)))
check('lignes : photo penchée de 4 degrés, dans un sens ou dans l\'autre', lecture.lignes_tsv(tsv_de(FEUILLE, 4)) == EN_LIGNES == lecture.lignes_tsv(tsv_de(FEUILLE, -4)),
      (lecture.lignes_tsv(tsv_de(FEUILLE, 4)), lecture.lignes_tsv(tsv_de(FEUILLE, -4))))
MACHINE = [(1, 1, 100, 100, 60, 30, 'Net'), (1, 1, 190, 100, 20, 30, 'à'), (1, 1, 240, 100, 100, 30, 'payer'), (1, 1, 370, 100, 60, 30, 'TTC'),
           (1, 1, 800, 100, 20, 30, '2'), (1, 1, 850, 100, 140, 30, '622,500')]
check('lignes : police « machine à écrire », espaces larges entre les mots mais une seule colonne de plus', lecture.lignes_tsv(tsv_de(MACHINE)) == ['Net à payer TTC   2 622,500'],
      lecture.lignes_tsv(tsv_de(MACHINE)))
BRUIT = FEUILLE + [(4, 1, 600, 500, 4, 60, '|'), (4, 2, 1200, 100, 90, 30, 'xQz', 6), (4, 3, 1200, 500, 60, 30, '___')]
check('lignes : traits de tableau et mots trop incertains écartés', lecture.lignes_tsv(tsv_de(BRUIT)) == EN_LIGNES, lecture.lignes_tsv(tsv_de(BRUIT)))
check('lignes : en-tête de la vraie commande, lignes vides et lignes mal formées sans effet',
      lecture.lignes_tsv('level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n\n5\tx\n' + tsv_de(FEUILLE) + '\n4\t1\t1\t1\t1\t0\t0\t0\t9\t9\t-1\t') == EN_LIGNES
      and lecture.lignes_tsv('') == [] and lecture.lignes_tsv('n\'importe quoi') == [])
premiere = tsv_de([(1, 1, 100, 500, 80, 30, 'Total'), (1, 1, 192, 500, 60, 30, 'TTC')])
seconde = [(1, 1, 101, 501, 80, 30, 'Tota1'), (1, 1, 192, 500, 60, 30, 'TTC'), (1, 1, 900, 500, 16, 30, '1'), (1, 1, 928, 500, 120, 30, '488,500')]
check('lectures réunies : les mots de la première, plus ce que la seconde a lu là où il n\'y avait rien', lecture.lignes_tsv(premiere, tsv_de(seconde)) == ['Total TTC   1 488,500'],
      lecture.lignes_tsv(premiere, tsv_de(seconde)))
check('lectures réunies : seconde lecture faite sur une image deux fois plus petite', lecture.lignes_tsv(premiere, (tsv_de(seconde, reduire=2), 2.0)) == ['Total TTC   1 488,500'])

check('PDF : texte suffisant ou non (vide, charabia de polices sans caractères)', lecture.texte_suffisant('Facture n° 12 du 07/12/2026 — Total TTC 1 488,500 dinars')
      and not lecture.texte_suffisant('') and not lecture.texte_suffisant(' \n \n ') and not lecture.texte_suffisant('(cid:12)(cid:45) total ' * 30)
      and not lecture.texte_suffisant('□■◊▯ ' * 40) and not lecture.texte_suffisant('Page 1'))
check('PDF : pages lues — toutes, ou les premières et les dernières', lecture._pages_a_lire(1, 8) == [1] and lecture._pages_a_lire(8, 8) == list(range(1, 9))
      and lecture._pages_a_lire(20, 8) == [1, 2, 3, 4, 17, 18, 19, 20] and lecture._pages_a_lire(10, 3) == [1, 2, 10] and lecture._pages_a_lire(2, 3) == [1, 2])
sale = 'Total' + chr(0x200B) + ' TTC' + chr(0) + chr(0x202E) + '\r\n\n\n\n\nNet' + chr(0x0C) + ' à payer   \n' + 'x' * 900 + '\n'
check('texte gardé : caractères invisibles et de commande retirés, lignes vides en trop aussi, lignes bornées',
      lecture._propre(sale) == 'Total TTC\n\nNet à payer\n' + 'x' * 400 and len(lecture._propre('ligne\n' * 20000)) <= lecture.TEXTE_MAXI)

# ── Taille d'une image, lue dans son en-tête ──
PNG_GRAND = b'\x89PNG\r\n\x1a\n' + struct.pack('>I', 13) + b'IHDR' + struct.pack('>IIBBBBB', 1823, 2488, 8, 2, 0, 0, 0) + bytes(40)     # l'en-tête d'une photo de 1823 × 2488
JPEG = b'\xff\xd8\xff\xe0' + struct.pack('>H', 16) + b'JFIF\x00' + bytes(9) + b'\xff\xdb' + struct.pack('>H', 4) + bytes(2) \
    + b'\xff\xc2' + struct.pack('>HBHH', 17, 8, 3508, 2480) + bytes(12)
WEBP = [b'RIFF' + bytes(4) + b'WEBPVP8X' + struct.pack('<I', 10) + bytes(4) + (1239).to_bytes(3, 'little') + (1753).to_bytes(3, 'little'),
        b'RIFF' + bytes(4) + b'WEBPVP8 ' + bytes(10) + struct.pack('<HH', 640, 480),
        b'RIFF' + bytes(4) + b'WEBPVP8L' + bytes(5) + struct.pack('<I', (800 - 1) | ((600 - 1) << 14))]
check('image : taille d\'un PNG, d\'un JPEG, d\'un GIF, d\'un WEBP (trois formes)', fichiers.taille_image(PNG_GRAND) == (1823, 2488) and fichiers.taille_image(JPEG) == (2480, 3508)
      and fichiers.taille_image(b'GIF89a' + struct.pack('<HH', 30, 40)) == (30, 40) and [fichiers.taille_image(w) for w in WEBP] == [(1240, 1754), (640, 480), (800, 600)],
      (fichiers.taille_image(PNG_GRAND), fichiers.taille_image(JPEG), [fichiers.taille_image(w) for w in WEBP]))
check('image : en-tête tronqué ou autre fichier → taille inconnue', fichiers.taille_image(b'\xff\xd8\xff\xe0\x00') is None and fichiers.taille_image(b'%PDF-1.7') is None
      and fichiers.taille_image(b'') is None and fichiers.taille_image(PNG_GRAND[:20]) is None)
check('image : finesse estimée comme celle d\'une feuille A4 qui remplit l\'image, entre 100 et 400', lecture.points_estimes(PNG_GRAND) == 213 and lecture.points_estimes(JPEG) == 300
      and lecture.points_estimes(b'GIF89a' + struct.pack('<HH', 30, 40)) == 100 and lecture.points_estimes(b'RIFF') == 200
      and lecture.points_estimes(b'GIF89a' + struct.pack('<HH', 9000, 9000)) == 400)


# ═══ 9. PDF : le texte contenu dans le fichier ═══
def pdf_texte(rangees):
    """Un PDF d'une page fabriqué à la main : chaque rangée est une ligne de texte en police Courier (colonnes alignées)."""
    proteger = lambda t: t.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')      # noqa: E731
    flux = ('BT /F1 10 Tf 13 TL 40 800 Td ' + ' '.join(f'({proteger(t)}) Tj T*' for t in rangees) + ' ET').encode('cp1252')
    objets = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
              b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>',
              b'<< /Length ' + str(len(flux)).encode() + b' >>\nstream\n' + flux + b'\nendstream',
              b'<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>']
    sortie, places = b'%PDF-1.4\n', []
    for n, objet in enumerate(objets, 1):
        places.append(len(sortie))
        sortie += str(n).encode() + b' 0 obj\n' + objet + b'\nendobj\n'
    table = len(sortie)
    sortie += b'xref\n0 ' + str(len(objets) + 1).encode() + b'\n0000000000 65535 f \n' + b''.join(f'{p:010d} 00000 n \n'.encode() for p in places)
    return sortie + b'trailer\n<< /Size ' + str(len(objets) + 1).encode() + b' /Root 1 0 R >>\nstartxref\n' + str(table).encode() + b'\n%%EOF\n'


AUJ = date.today()
AN = str(AUJ.year)
fr = lambda d: d.strftime('%d/%m/%Y')       # noqa: E731
DATE_F, ECHEANCE_F = AUJ - timedelta(days=20), AUJ + timedelta(days=10)
RANGEES_BETA = ['Fournisseur Beta Électronique et Câblage                         FACTURE',
                'Matricule fiscal : 1112223C/A/M/000                       N° FB-2026-00917',
                f'Tél : 74 000 111                                          Date : {fr(DATE_F)}',
                f'                                                          Échéance : {fr(ECHEANCE_F)}',
                f'Client : {NOTRE_NOM[:40]}   MF : {NOTRE_MF}',
                '', 'Réf.      Désignation                        Qté      P.U. HT     Montant HT',
                'CAB-6A    Câble réseau catégorie 6A            2      385,000        770,000',
                'RJ45      Connecteurs RJ45 (boîte de 100)      4      120,000        480,000',
                '', '                                        Total HT                1 250,000',
                '                                        TVA 19 %                  237,500',
                '                                        Timbre fiscal               1,000',
                '                                        Net à payer (TND)       1 488,500']
PDF_BETA = pdf_texte(RANGEES_BETA)
r = lecture.lire(PDF_BETA, 'application/pdf')
p = F.analyser(r['texte'], FOURNISSEURS, NOTRE_MF, NOTRE_NOM, [0, 7, 13, 19])
check('PDF : texte lu dans le fichier, sans reconnaissance de caractères', r['moyen'] == 'pdf' and r['pages'] == 1 and r['erreur'] == '' and F.SEPARATEUR not in r['texte']
      and 'Net à payer (TND)' in r['texte'] and 'Câble réseau catégorie 6A' in r['texte'], r)
check('PDF : colonnes gardées (plusieurs espaces entre libellé et montant)', re.search(r'Total HT {3,}1 250,000', r['texte']) is not None, r['texte'])
check('PDF : analyse complète', (p['numero'], p['date'], p['echeance'], p['tiers_id'], p['net'], lignes(p), p['timbre'])
      == ('FB-2026-00917', DATE_F, ECHEANCE_F, 1, 1488.5, [('Achats — TVA 19 %', 1250.0, 19)], True), p)
if pdf.disponible():
    # Les cinq factures d'exemple, changées en vrais PDF par le navigateur (comme le PDF qu'un fournisseur envoie par e-mail)
    PDF_REELS = {nom: pdf.html_vers_pdf(exemple(nom + '.html')) for nom in ('beta', 'sahel', 'atlas', 'artisan', 'hannibal')}
    obtenus = {nom: resume(analyser(lecture.lire(donnees, 'application/pdf')['texte'])) for nom, donnees in PDF_REELS.items()}
    check('PDF réels : les cinq factures d\'exemple lues en entier',
          obtenus == {'beta': ('FB-2026-00917', '2026-12-07', '2027-01-06', 1, 1488.5, [(1250.0, 19)], True),
                      'sahel': ('2026/001842', '2026-11-15', '2026-12-15', 2, 2344.2, [(1515.0, 19), (505.0, 7)], True),
                      'atlas': ('FAC/2026/0456', '2026-12-01', '2026-12-31', 3, 4106.5, [(3450.0, 19)], True),
                      'artisan': ('0047', '2026-12-03', None, None, 2622.5, [(2450.0, 7)], True),
                      'hannibal': ('HS-2612-031', '2026-12-20', '2027-01-19', 5, 1072.0, [(900.0, 19)], True)}, obtenus)
    # Un PDF sans texte : une page qui ne contient qu'une image, comme celui qui sort d'un scanner
    import base64
    PDF_IMAGE = pdf.html_vers_pdf('<!doctype html><body><img style="width:120mm" src="data:image/png;base64,'
                                  + base64.b64encode(png_essai(8, 8, 2, 8, [bytes([40, 60, 80] * 8)] * 8)).decode() + '"></body>')
else:
    PDF_REELS, PDF_IMAGE = {}, None
r = lecture.lire(b'%PDF-1.7\n' + bytes(range(256)) * 20, 'application/pdf')
check('PDF abîmé : pas de texte, la raison est dite, aucune erreur ne remonte', r['texte'] == '' and r['moyen'] == '' and 'illisible' in r['erreur'], r)
from pypdf import PdfReader, PdfWriter  # noqa: E402
protege = PdfWriter(clone_from=PdfReader(io.BytesIO(PDF_BETA)))
protege.encrypt('secret-de-test')
tampon = io.BytesIO()
protege.write(tampon)
r = lecture.lire(tampon.getvalue(), 'application/pdf')
check('PDF protégé par un mot de passe : dit en clair', r['texte'] == '' and r['erreur'] == 'ce PDF est protégé par un mot de passe', r)
long_pdf = PdfWriter()
for _ in range(12):
    long_pdf.add_page(PdfReader(io.BytesIO(PDF_BETA)).pages[0])
tampon = io.BytesIO()
long_pdf.write(tampon)
r = lecture.lire(tampon.getvalue(), 'application/pdf')
check('PDF de 12 pages : 8 pages lues (les premières et les dernières), le nombre de pages est noté', r['pages'] == 12 and r['texte'].count('FB-2026-00917') == 8, (r['pages'], r['texte'].count('FB-2026-00917')))


# ═══ 10. Outils lancés à part : de faux Tesseract et pdftoppm, qui notent comment ils sont appelés ═══
ATELIER = tempfile.mkdtemp(prefix='facturna-faux-outils-')
for nom in ('faux_tesseract.py', 'faux_pdftoppm.py'):
    shutil.copy(os.path.join(EXEMPLES, nom), ATELIER)
SORTIE = lambda nom: os.path.join(EXEMPLES, nom)       # noqa: E731


def consigne(**valeurs):
    """Dit aux faux outils quoi répondre, et efface le relevé de leurs appels."""
    with open(os.path.join(ATELIER, 'consigne.json'), 'w', encoding='utf-8') as f:
        json.dump(valeurs, f)
    if os.path.exists(os.path.join(ATELIER, 'appels.jsonl')):
        os.remove(os.path.join(ATELIER, 'appels.jsonl'))


def appels(outil=None):
    try:
        with open(os.path.join(ATELIER, 'appels.jsonl'), encoding='utf-8') as f:
            liste = [json.loads(l) for l in f if l.strip()]
    except OSError:
        return []
    return [a for a in liste if outil in (None, a['outil'])]


def option(appel, nom):
    return appel['args'][appel['args'].index(nom) + 1] if nom in appel['args'] else None


def outils(tesseract=True, pdftoppm=True):
    """Met en place (ou retire) les faux outils, puis fait constater à lecture.py ce qui est installé."""
    os.environ['TESSERACT_BIN'] = os.path.join(ATELIER, 'faux_tesseract.py') if tesseract else 'tesseract-absent-de-ce-poste'
    os.environ['PDFTOPPM_BIN'] = os.path.join(ATELIER, 'faux_pdftoppm.py') if pdftoppm else 'pdftoppm-absent-de-ce-poste'
    vues_scans._ESSAI.clear()
    return lecture.etat(relire=True)


etat = outils(False, False)
check('outils absents : constaté, et dit en clair', etat['tesseract'] == '' and etat['pdftoppm'] == '' and etat['langues'] == [] and etat['pypdf']
      and lecture.resume_etat() == 'lecteur de caractères absent, outil des PDF scannés absent', (etat, lecture.resume_etat()))
r = lecture.lire(PNG_GRAND, 'image/png')
check("image sans lecteur de caractères : pas de texte, la raison est dite", r['texte'] == '' and r['erreur'] == "le lecteur de caractères (Tesseract) n'est pas installé sur le serveur", r)
if PDF_IMAGE:
    r = lecture.lire(PDF_IMAGE, 'application/pdf')
    check('PDF scanné sans outil pour le changer en images : la raison est dite', r['texte'] == '' and r['pages'] == 1 and 'pdftoppm' in r['erreur'], r)
consigne()
etat = outils()
check('outils présents : versions et langues relevées', etat['tesseract'] == '5.5.0' and etat['langues'] == ['eng', 'fra', 'osd'] and etat['pdftoppm'] == '25.03.0'
      and lecture.resume_etat() == '' and lecture.langue() == 'fra', etat)

# Scan net : la première lecture suffit
consigne(sorties={'3': SORTIE('beta-scan.tsv'), '6': SORTIE('beta-photo-6.tsv')})
r = lecture.lire(PNG_GRAND, 'image/png')
recus = appels('tesseract')
check('image nette : une seule lecture, texte remis en lignes', r['moyen'] == 'image' and r['erreur'] == '' and F.SEPARATEUR not in r['texte'] and len(recus) == 1
      and re.search(r'Total HT {3}1 250,000', r['texte']) is not None, (r['erreur'], len(recus)))
check('image : Tesseract appelé en français, découpage automatique, finesse annoncée, sortie « tsv » sur la sortie standard',
      recus[0]['args'][1] == 'stdout' and recus[0]['args'][-1] == 'tsv' and option(recus[0], '-l') == 'fra' and option(recus[0], '--psm') == '3'
      and option(recus[0], '--dpi') == '213' and recus[0]['args'][0].endswith('scan.png'), recus[0]['args'])
secrets = [v for v in recus[0]['env'] if v in ('DATABASE_URL', 'SECRET_KEY', 'ADMIN_PASSWORD', 'ADMIN_USER', 'LOGO_DIR')]
check("outil : lancé sans les secrets du serveur dans son environnement, sur un seul cœur, dans un dossier à lui", secrets == [] and 'OMP_THREAD_LIMIT' in recus[0]['env']
      and 'DATABASE_URL' in os.environ and 'facturna-lecture-' in recus[0]['dossier'] and not os.path.exists(recus[0]['dossier']), (secrets, recus[0]['dossier']))

# Photo : la première lecture ne donne pas les montants, la deuxième les donne
consigne(sorties={'3': SORTIE('beta-photo-3.tsv'), '6': SORTIE('beta-photo-6.tsv'), '11': SORTIE('beta-photo-11.tsv')})
r = lecture.lire(PNG_GRAND, 'image/png')
check('photo : relue tant que l\'essentiel manque — deux lectures ici (découpages 3 puis 6), la troisième inutile',
      [option(a, '--psm') for a in appels('tesseract')] == ['3', '6'] and r['texte'].count(F.SEPARATEUR) == 1, [option(a, '--psm') for a in appels('tesseract')])
check('photo : les deux lectures croisées donnent tout', resume(analyser(r['texte'])) == ('FB-2026-00917', '2026-12-07', '2027-01-06', 1, 1488.5, [(1250.0, 19)], True), resume(analyser(r['texte'])))
consigne(sorties={'3': SORTIE('sahel-sans-finesse.tsv')})
r = lecture.lire(JPEG, 'image/jpeg')
check('image dont rien ne donne les montants : les trois lectures sont tentées, ce qui est lu est gardé',
      [option(a, '--psm') for a in appels('tesseract')] == ['3', '6', '11'] and r['moyen'] == 'image' and analyser(r['texte'])['numero'] == '2026/001842'
      and option(appels('tesseract')[0], '--dpi') == '300' and appels('tesseract')[0]['args'][0].endswith('scan.jpg'), [a['args'] for a in appels('tesseract')])

# Page tête en bas : confiance très basse → seconde lecture en cherchant le sens de la page
consigne(sorties={'3': SORTIE('beta-envers.tsv'), '1': SORTIE('beta-scan.tsv')})
r = lecture.lire(PNG_GRAND, 'image/png')
check('page tête en bas : relue en cherchant son sens (découpage 1), la meilleure des deux lectures est gardée',
      [option(a, '--psm') for a in appels('tesseract')] == ['3', '1'] and analyser(r['texte'])['compte_bon'], [option(a, '--psm') for a in appels('tesseract')])

# Pannes : image illisible, outil trop lent, français absent
consigne(echec=True)
r = lecture.lire(PNG_GRAND, 'image/png')
check("image que Tesseract ne sait pas ouvrir : dit en clair", r['texte'] == '' and r['erreur'] == "cette image n'a pas pu être lue (format non reconnu)", r)
consigne(sorties={'3': SORTIE('beta-scan.tsv')}, lent=30)
delais = lecture.DELAI_OUTIL, lecture.DELAI_TOTAL
lecture.DELAI_OUTIL, lecture.DELAI_TOTAL = 2, 8
debut = time.time()
r = lecture.lire(PNG_GRAND, 'image/png')
lecture.DELAI_OUTIL, lecture.DELAI_TOTAL = delais
check('outil trop lent : arrêté au bout du délai, la saisie à la main reste possible', r['texte'] == '' and r['erreur'] == 'la lecture a pris trop de temps' and time.time() - debut < 15,
      (r, round(time.time() - debut, 1)))
consigne(sorties={'3': SORTIE('beta-scan.tsv')}, langues=['eng', 'osd'])
etat = outils()
r = lecture.lire(PNG_GRAND, 'image/png')
check('français absent de Tesseract : signalé, la lecture se fait en anglais', lecture.resume_etat() == 'français absent du lecteur de caractères' and lecture.langue() == 'eng'
      and option(appels('tesseract')[-1], '-l') == 'eng' and r['texte'] != '', (lecture.resume_etat(), option(appels('tesseract')[-1], '-l')))

# PDF sorti d'un scanner : pages changées en images, puis lues
outils()
consigne(sorties={'3': SORTIE('beta-scan.tsv')})
if PDF_IMAGE:
    r = lecture.lire(PDF_IMAGE, 'application/pdf')
    conversions = appels('pdftoppm')
    check('PDF scanné : la page est changée en image grise à 300 points par pouce, puis lue',
          r['moyen'] == 'image' and r['pages'] == 1 and len(conversions) == 1 and option(conversions[0], '-r') == '300' and option(conversions[0], '-f') == '1' == option(conversions[0], '-l')
          and {'-singlefile', '-gray', '-png'} <= set(conversions[0]['args']) and conversions[0]['args'][-2].endswith('scan.pdf')
          and option(appels('tesseract')[0], '--dpi') == '300' and appels('tesseract')[0]['args'][0].endswith('page1.png') and analyser(r['texte'])['compte_bon'],
          (r['erreur'], [a['args'] for a in appels()]))
    trois_pages = PdfWriter()
    for _ in range(5):
        trois_pages.add_page(PdfReader(io.BytesIO(PDF_IMAGE)).pages[0])
    tampon = io.BytesIO()
    trois_pages.write(tampon)
    consigne(sorties={'3': SORTIE('sahel-sans-finesse.tsv')})
    r = lecture.lire(tampon.getvalue(), 'application/pdf')
    check('PDF scanné de 5 pages : les deux premières et la dernière sont lues', r['pages'] == 5 and sorted({option(a, '-f') for a in appels('pdftoppm')}) == ['1', '2', '5'],
          sorted({option(a, '-f') for a in appels('pdftoppm')}))
    consigne(echec_pdf=True)
    r = lecture.lire(PDF_IMAGE, 'application/pdf')
    check('PDF scanné que pdftoppm ne sait pas ouvrir : dit en clair', r['texte'] == '' and r['erreur'] == 'cette page du PDF ne peut pas être changée en image', r)
consigne()
image = lecture.image_de_page(PDF_BETA, 1)
check('page de PDF en image pour l\'écran : JPEG en couleurs', image.startswith(b'\xff\xd8') and b'image de la page 1' in image and {'-jpeg', '-singlefile'} <= set(appels('pdftoppm')[0]['args'])
      and '-gray' not in appels('pdftoppm')[0]['args'] and option(appels('pdftoppm')[0], '-r') == '120', appels('pdftoppm'))


# ═══ 11. Dans le logiciel : du fichier envoyé à la facture d'achat enregistrée ═══
c = b.admin()
suivre = lambda client, reponse: html.unescape(message(client, reponse))       # noqa: E731  la page où mène la réponse, messages compris
suivre(c, post(c, '/parametres', {'raison_sociale': NOTRE_NOM, 'matricule_fiscal': NOTRE_MF, 'timbre': '1.000', 'tva_rates': '0,7,13,19',
                                  'exercice_courant': AN, 'rs_rates': '0.5,1,1.5,3', 'delai_paiement': '30'}))
suivre(c, post(c, '/exercices/new', {'annee': AN, 'actif': 'on'}))
suivre(c, post(c, '/fournisseurs/new', {'raison_sociale': 'Fournisseur Beta Électronique et Câblage', 'matricule_fiscal': '1112223C/A/M/000'}))
BETA = b.one("SELECT id FROM tiers WHERE type='fournisseur'")['id']
LISTE = '/documents?type=achat'


def envoyer(client, *recus):
    return post(client, '/scans', {'scans': [(io.BytesIO(donnees), nom) for nom, donnees in recus]}, content_type='multipart/form-data')


def compte(table):
    return b.one(f'SELECT COUNT(*) AS n FROM {table}')['n']


def dernier_scan():
    return b.one("SELECT * FROM scans ORDER BY id DESC LIMIT 1")


def champ(page, nom):
    m = re.search(r'name="%s"[^>]*?value="([^"]*)"' % nom, page)
    return m.group(1) if m else None


def choisi(page):
    """Valeur du fournisseur choisi dans la liste déroulante (None : « — Sélectionner — »)."""
    liste = re.search(r'id="clientSelect".*?</select>', page, re.S).group(0)
    m = re.search(r'<option value="(\w+)"[^>]*\sselected', liste)
    return m.group(1) if m else None


outils()
consigne(sorties={'3': SORTIE('beta-scan.tsv')})
liste = c.get(LISTE).text
check("liste des factures d'achat : « Scanner une facture », par fichier ou par photo", 'Scanner une facture' in liste and 'action="/scans"' in liste and liste.count('name="scans"') == 2
      and 'capture="environment"' in liste and 'Factures scannées à vérifier' not in liste and 'lecture automatique est incomplète' not in liste)
check('autres listes : pas de bouton pour scanner', all('Scanner une facture' not in c.get(f'/documents?type={t}').text for t in ('facture', 'avoir_achat', 'commande_achat')))

# ── Un PDF reçu par e-mail ──
r = envoyer(c, ('Facture Beta décembre.pdf', PDF_BETA))
S1 = dernier_scan()
URL1 = f"/scans/{S1['id']}/new"
check("envoi d'un PDF : gardé, lu, et son formulaire d'achat s'ouvre", r.status_code == 302 and r.headers['Location'] == URL1 and (S1['etat'], S1['moyen'], S1['pages']) == ('lu', 'pdf', 1)
      and S1['nom'] == 'Facture Beta décembre.pdf' and S1['mime'] == 'application/pdf' and S1['taille'] == len(PDF_BETA) and bytes(S1['contenu']) == PDF_BETA
      and S1['ajoute_par'] == 'admin' and S1['document_id'] is None and appels('tesseract') == [], (r.status_code, r.headers.get('Location'), S1['etat'], S1['remarque']))
page = html.unescape(c.get(URL1).text)
check('après la lecture : le message dit ce qui a été lu', "« Facture Beta décembre.pdf » lu : le fournisseur, le numéro, la date, les montants. Vérifiez chaque champ avant d'enregistrer." in page)
check('formulaire : numéro, dates, fournisseur, ligne, timbre et total lus sur le scan', champ(page, 'numero') == 'FB-2026-00917' and champ(page, 'date_doc') == DATE_F.isoformat()
      and champ(page, 'date_echeance') == ECHEANCE_F.isoformat() and choisi(page) == str(BETA) and champ(page, 'desc_0') == 'Achats — TVA 19 %' and champ(page, 'qte_0') == '1'
      and champ(page, 'pu_0') == '1250.000' and '<option value="19" selected>' in page and 'name="avec_timbre" checked' in page and 'data-net="1488.500"' in page
      and champ(page, 'exercice') == AN, (champ(page, 'numero'), champ(page, 'date_doc'), champ(page, 'date_echeance'), choisi(page), champ(page, 'pu_0')))
check("formulaire : dit ce qui a été lu, d'où vient chaque valeur, et demande de vérifier", 'Facture scannée à vérifier' in page and 'Le logiciel a lu sur ce scan' in page
      and "Rien n'est enregistré avant." in page and page.count('Lu sur le scan : à vérifier') == 1 and page.count('Lue sur le scan : à vérifier') == 1
      and 'Reconnu sur le scan par son matricule fiscal : à vérifier' in page and 'Total lu sur le scan' in page and 'Plus tard' in page)
check('formulaire : le scan est montré à côté, page par page, avec le texte lu', f'<img src="/scans/{S1["id"]}/page/1"' in page and '<iframe' not in page and 'data-zoom="1"' in page
      and f'href="/scans/{S1["id"]}/fichier"' in page and 'Voir le texte lu sur le scan' in page and 'Net à payer (TND)' in page.split('<pre>')[1])
check("formulaire : rien n'est enregistré tant qu'il n'est pas envoyé ; le menu reste sur « Factures d'achat »", compte('documents') == 0 and compte('pieces') == 0
      and re.search(r'href="/documents\?type=achat" class="nav-link active"', page) is not None)
liste = html.unescape(c.get(LISTE).text)
check('liste : le scan attend sa vérification, avec ce qui y a été lu', 'Factures scannées à vérifier' in liste and f'href="{URL1}"' in liste and f'action="/scans/{S1["id"]}/delete"' in liste
      and f'Lu : Fournisseur Beta Électronique et Câblage · n° FB-2026-00917 · {fr(DATE_F)} · 1 488.500 TND' in liste, re.findall(r'<div class="lu[^>]*>[^<]*', liste))
r = c.get(f'/scans/{S1["id"]}/fichier')
check("fichier du scan : servi tel quel ; un PDF accepte d'être encadré par le logiciel lui-même, et par lui seul", r.status_code == 200 and r.data == PDF_BETA and r.mimetype == 'application/pdf'
      and r.headers['X-Frame-Options'] == 'SAMEORIGIN' and "frame-ancestors 'self'" in r.headers['Content-Security-Policy'] and "'none'; base-uri" in r.headers['Content-Security-Policy']
      and 'attachment' in c.get(f'/scans/{S1["id"]}/fichier?dl=1').headers['Content-Disposition'] and c.get(LISTE).headers['X-Frame-Options'] == 'DENY', dict(r.headers))
r = c.get(f'/scans/{S1["id"]}/page/1')
check("page du scan en image, pour l'écran", r.status_code == 200 and r.mimetype == 'image/jpeg' and r.data.startswith(b'\xff\xd8') and r.headers['X-Frame-Options'] == 'DENY'
      and c.get(f'/scans/{S1["id"]}/page/2').status_code == 404 and c.get(f'/scans/{S1["id"]}/page/0').status_code == 404)

SAISIE = {'type': 'achat', 'numero': 'FB-2026-00917', 'client_id': str(BETA), 'date_doc': DATE_F.isoformat(), 'date_echeance': ECHEANCE_F.isoformat(), 'exercice': AN,
          'avec_timbre': 'on', 'desc_0': 'Achats — TVA 19 %', 'qte_0': '1', 'pu_0': '1250.000', 'tva_0': '19', 'remise_0': '0'}
r = post(c, URL1, dict(SAISIE, numero='', notes='Livré le 5', pu_0='1300'))
page = html.unescape(c.get(r.headers['Location']).text)
check('saisie refusée (numéro vidé) : retour au formulaire du scan, avec le message et ce qui avait été tapé', r.status_code == 303 and r.headers['Location'] == URL1
      and 'Le numéro du document du fournisseur est obligatoire.' in page and champ(page, 'numero') == '' and champ(page, 'pu_0') == '1300.000' and '>Livré le 5</textarea>' in page
      and choisi(page) == str(BETA) and 'Lu sur le scan' not in page and compte('documents') == 0, (r.status_code, champ(page, 'pu_0')))
check('formulaire rouvert ensuite : de nouveau les valeurs lues sur le scan', champ(c.get(URL1).text, 'numero') == 'FB-2026-00917' and champ(c.get(URL1).text, 'pu_0') == '1250.000')
r = post(c, URL1, dict(SAISIE, notes='Vérifié à la main'))
D1 = doc_id(r)
page = suivre(c, r)
doc = b.doc(D1)
piece = b.one("SELECT nom, mime, taille, contenu, ajoute_par FROM pieces WHERE document_id=%s", (D1,))
apres = b.one("SELECT document_id, length(contenu) AS octets, texte FROM scans WHERE id=%s", (S1['id'],))
check("enregistrement : la facture d'achat est créée avec les valeurs vérifiées", (doc['type'], doc['numero'], doc['tiers_id'], doc['date_doc'], doc['date_echeance'], doc['notes'], doc['statut'])
      == ('achat', 'FB-2026-00917', BETA, DATE_F, ECHEANCE_F, 'Vérifié à la main', 'en_cours') and abs(doc['total_net'] - 1488.5) < 0.0005 and doc['timbre'] == 1.0
      and abs(doc['total_tva'] - 237.5) < 0.0005, doc)
check('enregistrement : le scan devient la pièce jointe de la facture', piece is not None and piece['nom'] == 'Facture Beta décembre.pdf' and piece['mime'] == 'application/pdf'
      and bytes(piece['contenu']) == PDF_BETA and piece['ajoute_par'] == 'admin' and compte('pieces') == 1 and (apres['document_id'], apres['octets'], apres['texte']) == (D1, 0, ''), apres)
check('enregistrement : message, et le scan visible sur la fiche de la facture', "Facture d'achat FB-2026-00917 enregistré. Le scan y est joint." in page and 'Facture Beta décembre.pdf' in page)
journal = [j['detail'] for j in b.rows("SELECT detail FROM journal WHERE action='Modification' ORDER BY id")]
check("journal : la réception du scan et l'enregistrement de la facture y figurent", any('« Facture Beta décembre.pdf » lu' in d and d.endswith('— /scans') for d in journal)
      and any('FB-2026-00917 enregistré. Le scan y est joint.' in d and d.endswith(f'— {URL1}') for d in journal), journal[-4:])
r, r2 = c.get(URL1), post(c, URL1, SAISIE)
check('scan déjà enregistré : son formulaire renvoie à la facture, un second envoi ne crée rien', r.status_code == 302 and r.headers['Location'] == f'/documents/{D1}'
      and r2.status_code == 302 and r2.headers['Location'] == f'/documents/{D1}' and compte('documents') == 1 and compte('pieces') == 1
      and 'est déjà enregistrée : la voici' in html.unescape(c.get(f'/documents/{D1}').text))
check("scan enregistré : sorti de la liste d'attente ; son fichier se lit désormais avec la facture", 'Factures scannées à vérifier' not in c.get(LISTE).text
      and c.get(f'/scans/{S1["id"]}/fichier').status_code == 404 and c.get(f'/scans/{S1["id"]}/page/1').status_code == 404)

# ── Une photo ou une image : caractères reconnus (faux Tesseract) ──
consigne(sorties={'3': SORTIE('beta-scan.tsv')})
r = envoyer(c, ('photo facture.png', PNG_GRAND))
S2 = dernier_scan()
page = html.unescape(c.get(r.headers['Location']).text)
check("envoi d'une image : caractères reconnus, formulaire rempli, image montrée à côté", (S2['etat'], S2['moyen'], S2['mime']) == ('lu', 'image', 'image/png')
      and champ(page, 'numero') == 'FB-2026-00917' and champ(page, 'date_doc') == '2026-12-07' and choisi(page) == str(BETA) and champ(page, 'pu_0') == '1250.000'
      and f'<img src="/scans/{S2["id"]}/fichier"' in page and 'data-zoom="-1"' in page and len(appels('tesseract')) == 1, (S2['etat'], S2['remarque'], champ(page, 'numero')))
r = post(c, f'/scans/{S2["id"]}/new', dict(SAISIE, date_doc='2026-12-07', date_echeance=''))
page = suivre(c, r)
check('même numéro chez le même fournisseur : enregistré, mais signalé', compte('documents') == 2 and 'porte déjà le numéro FB-2026-00917 pour ce fournisseur' in page
      and b.one("SELECT mime FROM pieces WHERE document_id=%s", (doc_id(r),))['mime'] == 'image/png')

# ── Un fournisseur encore inconnu : créé à l'enregistrement ──
RANGEES_INCONNU = ['Ets. Ben Exemple — Menuiserie Aluminium', "45 rue de l'Artisanat, 8000 Nabeul", 'Tél : 72 333 444     MF : 1357913/N/A/C/000', '',
                   f'FACTURE N° 0047                          Nabeul, le {fr(DATE_F)}', f'Client : {NOTRE_NOM[:30]}     MF : {NOTRE_MF}', '',
                   'Total H.T.            2 450,000', 'T.V.A. 7%               171,500', 'Timbre                    1,000', 'Net à payer TTC       2 622,500']
PDF_INCONNU = pdf_texte(RANGEES_INCONNU)
r = envoyer(c, ('menuisier.pdf', PDF_INCONNU))
URL3 = r.headers['Location']
page = html.unescape(c.get(URL3).text)
check('fournisseur inconnu : « Nouveau fournisseur » proposé, avec le nom et le matricule lus', choisi(page) == 'nouveau' and champ(page, 'nouveau_nom') == 'Ets. Ben Exemple — Menuiserie Aluminium'
      and champ(page, 'nouveau_mf') == '1357913N/A/C/000' and 'Fournisseur absent de votre liste' in page and champ(page, 'numero') == '0047' and champ(page, 'pu_0') == '2450.000'
      and '<option value="7" selected>' in page and 'À saisir vous-même : <strong>le fournisseur</strong>' in page, (choisi(page), champ(page, 'nouveau_nom'), champ(page, 'nouveau_mf')))
INCONNU = {'type': 'achat', 'numero': '0047', 'client_id': 'nouveau', 'nouveau_nom': '', 'nouveau_mf': '1357913N/A/C/000', 'date_doc': DATE_F.isoformat(), 'exercice': AN,
           'avec_timbre': 'on', 'desc_0': 'Achats — TVA 7 %', 'qte_0': '1', 'pu_0': '2450.000', 'tva_0': '7'}
fournisseurs = lambda: compte("tiers WHERE type='fournisseur'")       # noqa: E731
r = post(c, URL3, INCONNU)
page = html.unescape(c.get(r.headers['Location']).text)
check("nouveau fournisseur sans nom : refusé, rien n'est créé", r.status_code == 303 and 'Le nom du nouveau fournisseur est obligatoire' in page and fournisseurs() == 1 and compte('documents') == 2
      and choisi(page) == 'nouveau' and champ(page, 'nouveau_mf') == '1357913N/A/C/000')
r = post(c, URL3, dict(INCONNU, nouveau_nom='Ets. Ben Exemple', numero=''))
page = suivre(c, r)
check("saisie refusée pour une autre raison : le fournisseur tapé n'est pas créé non plus, et rien ne dit qu'il l'a été", r.status_code == 303 and fournisseurs() == 1
      and compte('documents') == 2 and '» ajouté.' not in page and champ(page, 'nouveau_nom') == 'Ets. Ben Exemple', re.findall(r'class="flash[^>]*>[^<]*', page))
r = post(c, URL3, dict(INCONNU, nouveau_nom='Ets. Ben Exemple'))
page = suivre(c, r)
nouveau = b.one("SELECT id, type, raison_sociale, matricule_fiscal FROM tiers WHERE raison_sociale='Ets. Ben Exemple'")
check("nouveau fournisseur : créé à l'enregistrement, rattaché à la facture, et dit", nouveau is not None and nouveau['type'] == 'fournisseur' and nouveau['matricule_fiscal'] == '1357913N/A/C/000'
      and b.doc(doc_id(r))['tiers_id'] == nouveau['id'] and abs(b.doc(doc_id(r))['total_net'] - 2622.5) < 0.0005 and 'Fournisseur « Ets. Ben Exemple » ajouté.' in page
      and "Facture d'achat 0047 enregistré. Le scan y est joint." in page and fournisseurs() == 2, nouveau)
r = envoyer(c, ('menuisier, facture suivante.pdf', PDF_INCONNU))
URL4 = r.headers['Location']
page = html.unescape(c.get(URL4).text)
check('fournisseur créé entre-temps : reconnu dès la lecture suivante', choisi(page) == str(nouveau['id']) and 'Reconnu sur le scan par son matricule fiscal' in page)
r = post(c, URL4, dict(INCONNU, nouveau_nom='Ben Exemple, autre écriture', numero='0048'))
suivre(c, r)
check('« nouveau fournisseur » au matricule déjà connu : la fiche existante est reprise, sans doublon', fournisseurs() == 2 and b.doc(doc_id(r))['tiers_id'] == nouveau['id'])

# ── Lecture impossible : le scan reste joint, la saisie se fait à la main ──
outils(False, False)
r = envoyer(c, ('photo floue.png', PNG_GRAND))
S5 = dernier_scan()
URL5 = r.headers['Location']
page = html.unescape(c.get(URL5).text)
check('lecture impossible : le scan est gardé, la raison est dite', (S5['etat'], S5['texte'], S5['moyen']) == ('illisible', '', '') and URL5 == f"/scans/{S5['id']}/new"
      and "« photo floue.png » est joint, mais la lecture automatique n'a pas abouti (le lecteur de caractères (Tesseract) n'est pas installé sur le serveur). "
          "Saisissez la facture à la main, le scan sous les yeux." in page, re.findall(r'class="flash[^>]*>[^<]*', page))
check("lecture impossible : formulaire vide à remplir, le scan sous les yeux, sans rien prétendre avoir lu", "La lecture automatique n'a rien donné" in page and champ(page, 'numero') == ''
      and champ(page, 'date_doc') == AUJ.isoformat() and choisi(page) is None and champ(page, 'pu_0') == '0' and f'<img src="/scans/{S5["id"]}/fichier"' in page
      and 'Lu sur le scan' not in page and 'Non trouvé sur le scan' not in page and 'Total lu sur le scan' not in page and 'Voir le texte lu' not in page)
liste = html.unescape(c.get(LISTE).text)
check('liste : scan sans lecture signalé ; le serveur dit que sa lecture automatique est incomplète', 'Lecture automatique sans résultat' in liste and 'à saisir à la main' in liste
      and 'la lecture automatique est incomplète' in liste and 'lecteur de caractères absent' in liste)
r = post(c, URL5, dict(SAISIE, numero='FB-2026-01002', date_echeance=''))
page = suivre(c, r)
check('lecture impossible : saisie à la main enregistrée, scan joint', b.doc(doc_id(r))['numero'] == 'FB-2026-01002' and "Le scan y est joint." in page
      and bytes(b.one("SELECT contenu FROM pieces WHERE document_id=%s", (doc_id(r),))['contenu']) == PNG_GRAND)
r = envoyer(c, ('à relire.png', PNG_GRAND))
S6 = dernier_scan()
URL6 = r.headers['Location']
outils()
consigne(sorties={'3': SORTIE('hannibal-scan.tsv')})
r = post(c, f'/scans/{S6["id"]}/lire')
page = suivre(c, r)
check('« Relire le scan » : relu, le formulaire se remplit', r.status_code == 302 and r.headers['Location'] == URL6 and dernier_scan()['etat'] == 'lu' and champ(page, 'numero') == 'HS-2612-031'
      and champ(page, 'pu_0') == '900.000' and '« à relire.png » lu : le numéro, la date, les montants ; à saisir : le fournisseur.' in page, champ(page, 'numero'))

# ── Suppression d'un scan en attente ──
r = post(c, f'/scans/{S6["id"]}/delete')
page = suivre(c, r)
check("suppression d'un scan en attente : retiré, et dit", r.status_code == 302 and r.headers['Location'] == LISTE and compte(f"scans WHERE id={S6['id']}") == 0
      and "Facture scannée « à relire.png » supprimée (elle n'était pas enregistrée dans les achats)." in page)
r = c.get(URL6)
check("retour sur un scan supprimé (flèche « Précédent ») : ramené à la liste avec un mot d'explication", r.status_code == 302 and r.headers['Location'] == LISTE
      and 'Facture scannée « à relire.png » : cette fiche a été supprimée' in html.unescape(c.get(LISTE).text))
r = c.get('/scans/99999/new')
check('scan inconnu : la page « introuvable » du logiciel, en français', r.status_code == 404 and 'lang="fr"' in r.text and post(c, '/scans/99999/lire').status_code == 404)

# ── Fichiers refusés ──
avant = compte('scans')
r = envoyer(c, ('programme.exe', b'MZ' + bytes(300)), ('page.html', b'<html><script>alert(1)</script></html>'), ('dessin.svg', b'<svg xmlns="http://www.w3.org/2000/svg"/>'))
page = suivre(c, r)
check('fichiers refusés : ni programme, ni page web, ni dessin vectoriel', r.headers['Location'] == LISTE and page.count('refusé : seuls les PDF et les images') == 3 and compte('scans') == avant)
r = envoyer(c, ('trop gros.pdf', b'%PDF-1.4\n' + bytes(10 * 1024 * 1024)))
check('fichier de plus de 10 Mo refusé', '« trop gros.pdf » dépasse 10 Mo.' in suivre(c, r) and compte('scans') == avant)
r = post(c, '/scans', {}, content_type='multipart/form-data')
check('envoi sans fichier : dit, rien de gardé', r.headers['Location'] == LISTE and 'Aucun fichier choisi.' in suivre(c, r) and compte('scans') == avant)
check("envoi venu d'un autre site : refusé", c.post('/scans', data={'scans': (io.BytesIO(PDF_BETA), 'x.pdf')}, content_type='multipart/form-data',
                                                    headers={'Origin': 'https://ailleurs.example'}).status_code == 403 and compte('scans') == avant)

# ── Plusieurs fichiers à la fois : ils attendent, chacun est lu à son ouverture ──
consigne(sorties={'3': SORTIE('beta-scan.tsv')})
r = envoyer(c, ('lot 1.pdf', PDF_BETA), ('lot 2.png', PNG_GRAND), ('lot 3.txt', b'pas une facture'))
lot = b.rows("SELECT id, etat, nom FROM scans WHERE document_id IS NULL ORDER BY id")
liste = suivre(c, r)
check('plusieurs fichiers : gardés sans être lus, retour à la liste', r.headers['Location'] == LISTE and [(s['nom'], s['etat']) for s in lot] == [('lot 1.pdf', 'recu'), ('lot 2.png', 'recu')]
      and '2 factures scannées reçues : ouvrez-les une par une' in liste and '« lot 3.txt » refusé' in liste and liste.count('Pas encore lue') == 2
      and f'action="/scans/{lot[0]["id"]}/lire"' in liste and appels('tesseract') == [], [(s['nom'], s['etat']) for s in lot])
page = html.unescape(c.get(f'/scans/{lot[0]["id"]}/new').text)
check("scan pas encore lu : son formulaire propose de le lire, sans rien prétendre", "Ce scan n'a pas encore été lu" in page and 'Lire le scan' in page and champ(page, 'numero') == ''
      and 'Lu sur le scan' not in page and 'Non trouvé sur le scan' not in page)
r = post(c, f'/scans/{lot[1]["id"]}/lire')
check('« Vérifier et enregistrer » sur un scan pas encore lu : il est lu à ce moment-là', r.headers['Location'] == f'/scans/{lot[1]["id"]}/new'
      and b.one("SELECT etat FROM scans WHERE id=%s", (lot[1]['id'],))['etat'] == 'lu' and champ(suivre(c, r), 'numero') == 'FB-2026-00917')
vues_scans.MAX_SCANS = len(lot)
r = envoyer(c, ('de trop.pdf', PDF_BETA))
check("trop de scans en attente : refusé avec une explication", f"{len(lot)} factures scannées attendent déjà d'être vérifiées" in suivre(c, r) and compte('scans WHERE document_id IS NULL') == len(lot))
vues_scans.MAX_SCANS = 40

# ── Droits : lecture seule, sans connexion, autre société ──
suivre(c, post(c, '/utilisateurs/new', {'username': 'lecteur', 'nom': 'Compte en lecture', 'role': 'lecture', 'password': 'Lecture-Code-22', 'confirmation': 'Lecture-Code-22'}))
lec = b.client('lecteur', 'Lecture-Code-22')
post(lec, '/compte/mot-de-passe', {'actuel': 'Lecture-Code-22', 'nouveau': 'Lecture-Code-33', 'confirmation': 'Lecture-Code-33'})
ATTENTE = lot[1]['id']
avant = compte('scans'), compte('documents')
envoyer(lec, ('interdit.pdf', PDF_BETA))
post(lec, f'/scans/{ATTENTE}/delete')
post(lec, f'/scans/{ATTENTE}/new', SAISIE)
post(lec, f'/scans/{ATTENTE}/lire')
liste = lec.get(LISTE).text
check('lecture seule : ni envoi, ni suppression, ni enregistrement', (compte('scans'), compte('documents')) == avant and 'Scanner une facture' not in liste
      and f'/scans/{ATTENTE}/delete' not in liste and f'/scans/{ATTENTE}/new' not in liste)
check('lecture seule : la liste d\'attente et les fichiers restent consultables', 'Factures scannées à vérifier' in liste and f'href="/scans/{ATTENTE}/fichier"' in liste
      and lec.get(f'/scans/{ATTENTE}/fichier').status_code == 200)
anonyme = A.app.test_client()
check("sans connexion : rien n'est accessible", all(anonyme.get(u).status_code == 302 and '/login' in anonyme.get(u).headers['Location']
                                                   for u in (f'/scans/{ATTENTE}/fichier', f'/scans/{ATTENTE}/new', f'/scans/{ATTENTE}/page/1'))
      and envoyer(anonyme, ('x.pdf', PDF_BETA)).status_code == 302 and compte('scans') == avant[0])
A.creer_espace('autre', 'Autre société', 'admin', 'Autre-Pass-1234')
autre = b.admin('autre', 'Autre-Pass-1234')
check("autre société : ni la liste d'attente, ni les fichiers, ni les formulaires de celle-ci", 'Factures scannées à vérifier' not in autre.get(LISTE).text
      and [autre.get(u).status_code for u in (f'/scans/{ATTENTE}/fichier', f'/scans/{ATTENTE}/new', f'/scans/{ATTENTE}/page/1')] == [404, 404, 404]
      and post(autre, f'/scans/{ATTENTE}/delete').status_code == 404 and compte(f'scans WHERE id={ATTENTE}') == 1 and b.one("SELECT COUNT(*) AS n FROM scans", code='autre')['n'] == 0)

# ── La facture supprimée emporte la trace de son scan ──
suivre(c, post(c, f'/documents/{D1}/delete'))
check('facture supprimée : sa pièce jointe et la trace de son scan partent avec elle', compte(f"scans WHERE id={S1['id']}") == 0 and compte(f'pieces WHERE document_id={D1}') == 0
      and c.get(URL1).status_code == 404)

# ── État de la lecture, lisible sans connexion (vérification d'une mise à jour) ──
outils(False, False)
r = anonyme.get('/healthz/lecture')
check('/healthz/lecture, sans connexion : dit ce qui manque, sans numéro de version', r.status_code == 200 and r.mimetype == 'text/plain'
      and r.text == 'lecture incomplète : lecteur de caractères absent, outil des PDF scannés absent', r.text)
if pdf.disponible():
    outils()
    with open(os.path.join(ATELIER, 'essai.tsv'), 'w', encoding='utf-8') as f:
        f.write(tsv_de([(1, 1, 300, 300, 200, 60, 'Facture'), (1, 1, 520, 300, 60, 60, 'N°'), (1, 1, 600, 300, 420, 60, 'ESSAI-2026-0042'),
                        (1, 2, 300, 420, 140, 60, 'Total'), (1, 2, 460, 420, 110, 60, 'TTC'), (1, 2, 640, 420, 30, 60, '1'), (1, 2, 690, 420, 200, 60, '488,500')]))
    consigne(sorties={'3': os.path.join(ATELIER, 'essai.tsv')})
    r = anonyme.get('/healthz/lecture')
    essai = appels()
    check("/healthz/lecture : essai complet — une page fabriquée en PDF, changée en image, lue, vérifiée", r.text == 'lecture ok' and [a['outil'] for a in essai] == ['pdftoppm', 'tesseract']
          and anonyme.get('/healthz/lecture').text == 'lecture ok' and len(appels()) == 2, (r.text, [a['args'] for a in essai]))
    outils()
    consigne(sorties={'3': SORTIE('beta-scan.tsv')})
    check("/healthz/lecture : page d'essai mal lue → signalé", anonyme.get('/healthz/lecture').text == "lecture incomplète : la page d'essai a été mal lue")
    # La panne est passée (le faux Tesseract relit bien la page d'essai) : l'essai manqué n'est refait qu'au bout de cinq minutes
    with open(os.path.join(ATELIER, 'essai.tsv'), 'w', encoding='utf-8') as f:
        f.write(tsv_de([(1, 1, 300, 300, 200, 60, 'Facture'), (1, 1, 520, 300, 60, 60, 'N°'), (1, 1, 600, 300, 420, 60, 'ESSAI-2026-OO42'),
                        (1, 2, 300, 420, 140, 60, 'Total'), (1, 2, 460, 420, 110, 60, 'TTC'), (1, 2, 640, 420, 250, 60, '1488,500')]))
    consigne(sorties={'3': os.path.join(ATELIER, 'essai.tsv')})
    check("/healthz/lecture : un essai manqué n'est pas refait à chaque appel (l'adresse est publique)",
          anonyme.get('/healthz/lecture').text.startswith('lecture incomplète') and appels() == [])
    vues_scans._ESSAI['heure'] -= 400
    check("/healthz/lecture : il est refait au bout de cinq minutes ; un O lu pour un zéro, un espace en moins ne comptent pas",
          anonyme.get('/healthz/lecture').text == 'lecture ok' and [a['outil'] for a in appels()] == ['pdftoppm', 'tesseract'])
check('/healthz inchangé : « ok » et la version', anonyme.get('/healthz').text == f'ok {A.VERSION}')

shutil.rmtree(ATELIER, ignore_errors=True)
b.fin()
