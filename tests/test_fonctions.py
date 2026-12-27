"""Retenue à la source, règlements, échéancier, relevés, exports, catalogue, bons, pièces jointes, e-mails.

Les montants attendus sont calculés à la main dans les commentaires.
Les dates sont relatives à aujourd'hui : la suite reste valable n'importe quel jour.
"""
import email
import json
import email.policy
import io
import os
import re
import socket
import subprocess
import sys
from datetime import date, timedelta

from aiosmtpd.controller import Controller
from openpyxl import load_workbook
from pypdf import PdfReader

from outils import MDP, RACINE, Banc, doc_id, message, post

b = Banc()
A, check = b.A, b.check
import vues_courriel  # noqa: E402
import vues_reglements  # noqa: E402

J = date.today()
AN = str(J.year)


def jour(n):
    return (J + timedelta(days=n)).isoformat()


contexte = b.contexte     # appelle une fonction de l'application dans l'espace de la société de test


# ═══ Mise à niveau d'une base d'avant les règlements ═══
b.sql("INSERT INTO tiers (type, raison_sociale) VALUES ('client', 'Ancien client')")
b.sql("""INSERT INTO documents (type, numero, tiers_id, date_doc, exercice, statut, timbre)
         VALUES ('facture', 'FA-ANCIENNE-1', 1, %s, %s, 'paye', 1)""", (J - timedelta(days=200), AN))
b.sql("INSERT INTO lignes (document_id, description, quantite, prix_unitaire, tva) VALUES (1, 'Ancienne', 1, 100, 19)")
b.sql("UPDATE meta SET valeur = '1' WHERE cle = 'schema'")
b.sql("DROP INDEX documents_numero_auto_uq")
A.init_db()
r = b.rows("SELECT montant, mode, cree_par FROM reglements")
check('mise à niveau : règlement de reprise pour la facture déjà payée', r == [{'montant': 120.0, 'mode': 'autre', 'cree_par': 'reprise'}], r)
check('mise à niveau : version du schéma notée', b.one("SELECT valeur FROM meta WHERE cle='schema'")['valeur'] == '2')
check('mise à niveau : index de numérotation recréé', b.one("SELECT 1 AS x FROM pg_indexes WHERE indexname='documents_numero_auto_uq'") is not None)
A.init_db()
check('mise à niveau : rejouée sans doublon', b.one("SELECT COUNT(*) n FROM reglements")['n'] == 1)
check('ancienne facture : reste dû nul', abs(b.doc(1)['reste']) < 0.001 and b.doc(1)['statut'] == 'paye')

c = b.admin()
post(c, '/parametres', {'raison_sociale': 'D-Technology', 'matricule_fiscal': '1234567A/A/M/000', 'adresse': '12 rue du Lac, Tunis',
                        'email': 'contact@exemple.tn', 'tel': '+216 71 000 000', 'rib': 'Banque — 08 000 000123',
                        'timbre': '1.000', 'tva_rates': '0,7,13,19', 'exercice_courant': AN,
                        'rs_rates': '0.5,1,1.5,3', 'delai_paiement': '30'})
post(c, '/exercices/new', {'annee': AN, 'actif': 'on'})
for nom, mail, rs in (('Société Alpha', 'alpha@exemple.tn', '1.5'), ('Ministère X', 'ministere@exemple.tn', '1.5'),
                      ('Client Gamma', 'gamma@exemple.tn', '0'), ('Client sans mail', '', '0')):
    post(c, '/clients/new', {'raison_sociale': nom, 'email': mail, 'rs_taux': rs, 'matricule_fiscal': '7654321B/A/M/000'})
post(c, '/fournisseurs/new', {'raison_sociale': 'Fournisseur Beta', 'email': 'beta@exemple.tn', 'rs_taux': '1', 'matricule_fiscal': '1112223C/A/M/000',
                              'adresse': 'Zone industrielle, Sfax'})
T = {r['raison_sociale']: r['id'] for r in b.rows("SELECT id, raison_sociale FROM tiers")}
ALPHA, MIN, GAMMA, SANS, BETA = T['Société Alpha'], T['Ministère X'], T['Client Gamma'], T['Client sans mail'], T['Fournisseur Beta']
check('taux de retenue du tiers enregistré', b.one("SELECT rs_taux FROM tiers WHERE id=%s", (ALPHA,))['rs_taux'] == 1.5)


def creer(type_, tiers, quand, lignes, **extra):
    data = {'type': type_, 'client_id': tiers, 'exercice': AN, 'date_doc': quand}
    for i, (d, qte, pu, tva) in enumerate(lignes):
        data.update({f'desc_{i}': d, f'qte_{i}': str(qte), f'pu_{i}': str(pu), f'tva_{i}': str(tva)})
    data.update(extra)
    return doc_id(post(c, '/documents/new', data))


def regler(did, montant, mode='virement', quand=None, retenue=True, **extra):
    data = dict({'montant': str(montant), 'mode': mode, 'date_reglement': quand or J.isoformat()}, **extra)
    if retenue:
        data['avec_retenue'] = 'on'
    return post(c, f'/documents/{did}/reglements', data)


def lignes_reglement(did):
    return [(r['mode'], r['montant']) for r in b.rows("SELECT mode, montant FROM reglements WHERE document_id=%s ORDER BY id", (did,))]


def m3(x):
    return round(x, 3)


# ═══ 1. RETENUE À LA SOURCE ═══
# F1 : 2000 HT à 19 % → TVA 380, TTC 2380, timbre 1 → net 2381. Retenue 1,5 % du TTC = 35,700.
f1 = creer('facture', ALPHA, jour(-40), [('Installation', 1, 2000, 19)], avec_timbre='on', rs_taux='1.5')
d = b.doc(f1)
check('F1 : net 2381, retenue attendue 35.700', (m3(d['total_net']), m3(d['rs_attendue'])) == (2381.0, 35.7), (d['total_net'], d['rs_attendue']))
check('F1 : argent à encaisser 2345.300', m3(d['net_restant']) == 2345.3 and m3(d['reste']) == 2381.0, d['net_restant'])
t = c.get(f'/documents/{f1}').text
check('F1 : fiche avec retenue et net après retenue', 'Retenue à la source 1.5 %' in t and '2 345.300' in t and '35.700' in t)
t = c.get(f'/documents/{f1}/pdf').text
check('F1 : facture imprimable avec la retenue', 'Retenue à la source 1.5 %' in t and 'À régler après retenue' in t and '2 345.300 TND' in t)
check('F1 : le montant en lettres reste celui de la facture', 'Deux mille trois cent quatre-vingt-un dinars' in t)
r = regler(f1, 2345.3, 'cheque', jour(-5), reference='CHQ-001')
check('F1 : chèque + retenue enregistrés ensemble', lignes_reglement(f1) == [('cheque', 2345.3), ('retenue', 35.7)], lignes_reglement(f1))
d = b.doc(f1)
check('F1 : soldée', d['statut'] == 'paye' and abs(d['reste']) < 0.001 and A.vues_documents.etat(d)[0] == 'paye')
check('F1 : message de confirmation', 'Document soldé' in message(c, r))
rid = b.one("SELECT id FROM reglements WHERE document_id=%s AND mode='retenue'", (f1,))['id']
check('vente : pas de certificat à imprimer (il vient du client)', c.get(f'/reglements/{rid}/certificat').status_code == 404)

# F2 : 1000 HT à 19 % → 1190 + timbre 1 = 1191. Retenue 1,5 % × 1190 = 17,850 → à encaisser 1173,150.
f2 = creer('facture', ALPHA, jour(-40), [('Maintenance', 1, 1000, 19)], avec_timbre='on', rs_taux='1.5')
regler(f2, 500, 'especes', jour(-5))
# part = 500 / 1173,15 = 0,426203… → retenue 17,85 × 0,426203 = 7,608
d = b.doc(f2)
check('F2 : acompte 500 + retenue proportionnelle 7.608', lignes_reglement(f2) == [('especes', 500.0), ('retenue', 7.608)], lignes_reglement(f2))
check('F2 : reste 683.392 dont retenue 10.242, à encaisser 673.150',
      (m3(d['reste']), m3(d['rs_restante']), m3(d['net_restant'])) == (683.392, 10.242, 673.15), (d['reste'], d['rs_restante'], d['net_restant']))
check('F2 : état partiel ou en retard, non soldée', d['statut'] == 'en_cours' and A.vues_documents.etat(d)[0] in ('partiel', 'retard'))
regler(f2, 673.15, 'virement', jour(-5))
d = b.doc(f2)
check('F2 : solde final, retenue totale exactement 17.850', d['statut'] == 'paye' and m3(d['rs_faite']) == 17.85 and abs(d['reste']) < 0.001, d['rs_faite'])

# F3 : le client paie sans remettre le certificat → la retenue reste à constater
f3 = creer('facture', ALPHA, jour(-40), [('Audit', 1, 1000, 19)], avec_timbre='on', rs_taux='1.5')
regler(f3, 1173.15, 'virement', jour(-5), retenue=False)
d = b.doc(f3)
check('F3 : payé sans retenue → reste 17.850, plus rien à encaisser', d['statut'] == 'en_cours' and m3(d['reste']) == 17.85 and abs(d['net_restant']) < 0.001, (d['reste'], d['net_restant']))
r = regler(f3, 18, 'retenue', jour(-1))
check('règlement supérieur au reste refusé', 'dépasse le reste dû' in message(c, r) and len(lignes_reglement(f3)) == 1)
r = regler(f3, 0, 'virement'); check('montant nul refusé', 'supérieur à zéro' in message(c, r))
r = regler(f3, 5, 'bitcoin'); check('mode inconnu refusé', 'Mode de règlement inconnu' in message(c, r))
regler(f3, 17.85, 'retenue', jour(-1), reference='CERT-77')
check('F3 : retenue saisie à la main avec son certificat → soldée', b.doc(f3)['statut'] == 'paye'
      and b.one("SELECT reference FROM reglements WHERE document_id=%s AND mode='retenue'", (f3,))['reference'] == 'CERT-77')

# F4 : marché public, 10000 HT → TVA 1900, TTC 11900, net 11901.
#      Retenue 1,5 % × 11900 = 178,500 ; retenue de TVA 25 % × 1900 = 475 → à encaisser 11247,500.
f4 = creer('facture', MIN, jour(-40), [('Marché', 1, 10000, 19)], avec_timbre='on', rs_taux='1.5', rs_tva_taux='25')
d = b.doc(f4)
check('F4 : retenue 178.500 + retenue de TVA 475.000', (m3(d['rs_attendue']), m3(d['rs_tva_attendue']), m3(d['net_restant'])) == (178.5, 475.0, 11247.5),
      (d['rs_attendue'], d['rs_tva_attendue'], d['net_restant']))
regler(f4, 11247.5, 'virement', jour(-5))
check('F4 : virement + deux retenues', lignes_reglement(f4) == [('virement', 11247.5), ('retenue', 178.5), ('retenue_tva', 475.0)] and b.doc(f4)['statut'] == 'paye', lignes_reglement(f4))

# Option « timbre dans la base » : 1,5 % × (2380 + 1) = 35,715
f5 = creer('facture', ALPHA, jour(0), [('Option', 1, 2000, 19)], avec_timbre='on', rs_taux='1.5')
check('base de la retenue hors timbre par défaut', m3(b.doc(f5)['rs_attendue']) == 35.7)
b.sql("UPDATE societe SET rs_base_timbre = TRUE")
check('option : timbre inclus dans la base → 35.715', m3(b.doc(f5)['rs_attendue']) == 35.715, b.doc(f5)['rs_attendue'])
b.sql("UPDATE societe SET rs_base_timbre = FALSE")
post(c, f'/documents/{f5}/annuler', {'annuler': '1'})
r = regler(f5, 10); check('règlement refusé sur un document annulé', 'annulé' in message(c, r))

# Achat A1 : c'est nous qui retenons. 5000 HT → 5950 TTC ; retenue 1 % = 59,500 → à verser 5890,500.
a1 = creer('achat', BETA, jour(-38), [('Serveur', 1, 5000, 19)], numero='FB-100', rs_taux='1')
regler(a1, 5890.5, 'virement', jour(-5))
check('A1 : virement 5890.500 + retenue 59.500', lignes_reglement(a1) == [('virement', 5890.5), ('retenue', 59.5)] and b.doc(a1)['statut'] == 'paye', lignes_reglement(a1))
ret = b.one("SELECT id, reference FROM reglements WHERE document_id=%s AND mode='retenue'", (a1,))
check('A1 : numéro de certificat attribué', re.fullmatch(r'RS-\d{4}-\d{5}', ret['reference']) is not None, ret['reference'])
r = c.get(f"/reglements/{ret['id']}/certificat")
check('certificat de retenue du fournisseur', r.status_code == 200 and "Certificat de retenue d'impôt" in r.text.replace('&#39;', "'")
      and 'Fournisseur Beta' in r.text and '59.500' in r.text and '5 950.000' in r.text and '5 890.500' in r.text and ret['reference'] in r.text)
check('certificat : montant en lettres', 'Cinquante-neuf dinars et cinq cents millimes' in r.text)
vir = b.one("SELECT id FROM reglements WHERE document_id=%s AND mode='virement'", (a1,))['id']
check("pas de certificat pour un règlement ordinaire", c.get(f'/reglements/{vir}/certificat').status_code == 404)

# État des retenues : comptées à la date du règlement
res = contexte(vues_reglements.retenues_periode, J - timedelta(days=6), J - timedelta(days=4))
subies = m3(sum(x['montant'] for x in res['subies'] if x['mode'] == 'retenue'))
check('retenues subies sur la période : 35.7 + 17.85 + 178.5 = 232.050', subies == 232.05, subies)
check('retenue de TVA subie : 475', m3(sum(x['montant'] for x in res['subies'] if x['mode'] == 'retenue_tva')) == 475.0)
check('retenue opérée sur le fournisseur : 59.500, montant brut retrouvé', [(x['montant'], x['brut']) for x in res['operees']] == [(59.5, 5950.0)], res['operees'])
check('retenue du lendemain hors période', all(x['reference'] != 'CERT-77' for x in res['subies']))
t = c.get(f'/retenues?du={jour(-6)}&au={jour(-4)}').text
check('page des retenues', '232.050' in t and '475.000' in t and '59.500' in t and 'Fournisseur Beta' in t and 'Certificat' in t)
check('page des retenues : période par défaut', c.get('/retenues').status_code == 200)
t = c.get(f'/tva?du={jour(-6)}&au={jour(-4)}').text
check('page TVA : TVA retenue par les clients signalée', 'TVA retenue à la source par vos clients' in t and '475.000' in t)

# ═══ 2. RÈGLEMENTS, ÉCHÉANCIER, RELEVÉ DE COMPTE ═══
# E1 : 1191 (échue depuis 100 jours) · E2 : 120 dont 20 réglés (échue depuis 10 jours) · E3 : 214 + 1 = 215 (non échue)
e1 = creer('facture', GAMMA, jour(-130), [('Ancienne prestation', 1, 1000, 19)], avec_timbre='on')
e2 = creer('facture', GAMMA, jour(-40), [('Petite prestation', 1, 100, 19)], avec_timbre='on')
e3 = creer('facture', GAMMA, jour(0), [('Prestation récente', 1, 200, 7)], avec_timbre='on')
regler(e2, 20, 'especes', jour(-3))
avg = creer('avoir', GAMMA, jour(-2), [('Geste commercial', 1, 50, 0)])
docs = contexte(vues_reglements.impayes, 'vente')
check('échéancier : 3 factures, de la plus ancienne à la plus récente', [x['id'] for x in docs] == [e1, e2, e3], [x['numero'] for x in docs])
check('échéancier : retards et tranches', [(x['jours'], x['tranche'], m3(x['reste'])) for x in docs] == [(100, 'plus', 1191.0), (10, 'j30', 100.0), (-30, 'non_echu', 215.0)],
      [(x['jours'], x['tranche'], x['reste']) for x in docs])
t = c.get('/echeancier').text
check('page échéancier', '1 506.000' in t and '1 291.000' in t and 'Client Gamma' in t and '100 j' in t and 'FA-ANCIENNE-1' not in t)
check('états affichés : en retard, partiel', A.vues_documents.etat(b.doc(e1))[0] == 'retard' and A.vues_documents.etat(b.doc(e3))[0] == 'en_cours')
t = c.get('/documents?type=facture&statut=retard&exercice=').text
check('liste filtrée « en retard »', b.doc(e1)['numero'] in t and b.doc(e2)['numero'] in t and b.doc(e3)['numero'] not in t)
t = c.get('/').text
check('tableau de bord : 1 506.000 à encaisser', '1 506.000' in t and '3 facture(s) client non soldée(s)' in t)
check('échéancier fournisseurs vide', 'Aucune facture fournisseur à payer' in c.get('/echeancier?sens=achat').text)
texte = lambda url: ' '.join(c.get(url).text.replace('&#39;', "'").split())   # noqa: E731  (texte lisible, espaces réduits)
t = texte('/echeancier?sens=achat')
check("échéancier vide : il dit pourquoi — factures soldées — et mène aux factures payées",
      "1 facture d'achat est soldée : il ne reste rien à payer." in t and 'href="/documents?type=achat&statut=paye&exercice="' in t
      and 'payée comptant' not in t and 'supprimez le règlement' in t, t[t.find('Aucune facture'):][:400])

# Relevé de Gamma : 1191 + 120 − 20 − 50 + 215 = 1456
ouverture, mouv = contexte(vues_reglements.mouvements_tiers, GAMMA, J - timedelta(days=10), J)
check('relevé : solde antérieur 1311', ouverture == 1311.0, ouverture)
check('relevé : règlement, avoir, facture dans la période', [(x['debit'], x['credit'], x['solde']) for x in mouv] == [(0.0, 20.0, 1291.0), (0.0, 50.0, 1241.0), (215.0, 0.0, 1456.0)],
      [(x['debit'], x['credit'], x['solde']) for x in mouv])
t = c.get(f'/clients/{GAMMA}/releve?du={jour(-10)}&au={jour(0)}').text
check('page du relevé de compte', '1 311.000' in t and '1 456.000 TND' in t and 'Solde antérieur' in t and 'Espèces' in t)
r = c.get(f'/clients/{GAMMA}/releve?du={jour(-10)}&au={jour(0)}&format=xlsx')
ws = load_workbook(io.BytesIO(r.data)).active
check('relevé en Excel', r.status_code == 200 and ws.cell(ws.max_row, 1).value == 'Total' and ws.cell(ws.max_row, 6).value == 1456.0
      and ws.cell(2, 2).value == 'Solde antérieur' and ws.cell(2, 6).value == 1311.0)
check('relevé en CSV', c.get(f'/clients/{GAMMA}/releve?format=csv').data.startswith(b'\xef\xbb\xbfDate;Libell'))
check("relevé d'un fournisseur via /clients → 404", c.get(f'/clients/{BETA}/releve').status_code == 404)
t = c.get('/clients').text
check('liste des clients : solde de Gamma 1 456.000', '1 456.000' in t and 'RS 1.5 %' in t)

# Suppression et annulation protégées par les règlements
post(c, f'/documents/{e2}/delete')
check('document avec règlement non supprimable', b.doc(e2) is not None)
r = post(c, f'/documents/{e2}/annuler', {'annuler': '1'})
t = message(c, r)
check('document avec règlement non annulable', b.doc(e2)['statut'] == 'en_cours' and 'Annulation impossible' in t
      and t[t.find('Annulation impossible'):].split('</div>')[0].count('règlement') >= 1, t[t.find('Annulation'):][:200])
rg = b.one("SELECT id FROM reglements WHERE document_id=%s", (e2,))['id']
post(c, f'/reglements/{rg}/delete')
check('règlement supprimé : la facture redevient entièrement due', m3(b.doc(e2)['reste']) == 120.0)
regler(e2, 20, 'especes', jour(-3))
r = post(c, f'/documents/{f1}/delete')
t = message(c, r).replace('&#39;', "'")
check('facture réglée : suppression sans confirmation des règlements refusée, avec le chemin à suivre', b.doc(f1) is not None
      and 'porte 2 règlements (2 381.000 TND)' in t and 'corbeille en haut de la fiche' in t, t[t.find('impossible'):][:300])
r = post(c, f'/documents/{f1}/annuler', {'annuler': '1'})
t = message(c, r).replace('&#39;', "'")
check("annulation refusée tant que les règlements existent, avec l'explication", b.doc(f1)['statut'] == 'paye'
      and 'Annulation impossible' in t and 'porte 2 règlements' in t and 'avoir' in t)
t = c.get(f'/documents/{f1}').text
# Les messages sont écrits en JSON dans la page (accents et apostrophes en \uXXXX) : on les décode pour les lire
confirmation = json.loads(re.search(r'return confirm\((".*?")\);', t).group(1))
check('fiche : la corbeille demande de confirmer la suppression AVEC les 2 règlements, chiffrés',
      'name="avec_reglements" value="1"' in t and 'return supprimerAvecReglements();' in t
      and confirmation.startswith(f"Supprimer définitivement la facture {b.doc(f1)['numero']} et ses 2 règlements (2 381.000 TND) ?\n\n"
                                  "Les paiements enregistrés seront effacés eux aussi. Cette action ne peut pas être annulée."), confirmation)
alerte = json.loads(re.search(r'alert\((".*?")\);', t).group(1))
check("fiche : « Annuler » explique pourquoi c'est impossible, sans rien envoyer", 'annulationImpossible(); return false;' in t
      and alerte.startswith("Ce document porte 2 règlements (2 381.000 TND) : il ne peut pas être annulé tant qu'ils existent."), alerte)
t = c.get(f'/documents/{e3}').text
check('fiche sans règlement : suppression et annulation habituelles, avec confirmation', 'supprimerAvecReglements' not in t
      and 'avec_reglements' not in t and "return confirm('Supprimer définitivement ce document" in t)

# Paiement comptant à la saisie : 1000 HT → 1190 ; retenue 1 % = 11,900 → 1178,100 versés
a2 = creer('achat', BETA, jour(0), [('Câbles', 1, 1000, 19)], numero='FB-101', rs_taux='1', paiement_comptant='especes')
check('achat payé comptant à la saisie, retenue comprise', lignes_reglement(a2) == [('especes', 1178.1), ('retenue', 11.9)] and b.doc(a2)['statut'] == 'paye', lignes_reglement(a2))
# Modifier une facture déjà réglée : alerte si les règlements dépassent
r = post(c, f'/documents/{a2}/edit', {'type': 'achat', 'client_id': BETA, 'exercice': AN, 'date_doc': jour(0), 'numero': 'FB-101', 'rs_taux': '1',
                                      'desc_0': 'Câbles', 'qte_0': '1', 'pu_0': '500', 'tva_0': '19'})
check('modification sous le montant réglé : alerte', 'les règlements dépassent' in message(c, r))
post(c, f'/documents/{a2}/edit', {'type': 'achat', 'client_id': BETA, 'exercice': AN, 'date_doc': jour(0), 'numero': 'FB-101', 'rs_taux': '1',
                                  'desc_0': 'Câbles', 'qte_0': '1', 'pu_0': '1000', 'tva_0': '19'})
t = texte('/echeancier?sens=achat')
check("échéancier vide : une facture « payée comptant » dès la saisie est signalée comme telle",
      "2 factures d'achat sont soldées, dont 1 enregistrée « payée comptant » dès la saisie" in t, t[t.find('Aucune facture'):][:400])

# ═══ 3. EXPORTS ═══
du, au = jour(-200), jour(0)
syn = contexte(A.synthese, J - timedelta(days=200), J)
r = c.get(f'/exports/ventes.xlsx?du={du}&au={au}')
wb = load_workbook(io.BytesIO(r.data)); ws = wb.active
entetes = [x.value for x in ws[1]]
check('journal des ventes : colonnes ventilées par taux', r.status_code == 200 and ws.title == 'Journal des ventes'
      and all(x in entetes for x in ('Base 0 %', 'Base 7 %', 'Base 19 %', 'TVA 7 %', 'TVA 19 %', 'Timbre', 'Net TTC', 'Retenue à la source', 'Reste dû')), entetes)
col = {x: i + 1 for i, x in enumerate(entetes)}
ligne_f1 = next(i for i in range(2, ws.max_row + 1) if ws.cell(i, col['N° pièce']).value == b.doc(f1)['numero'])
check('journal des ventes : ligne de F1', [ws.cell(ligne_f1, col[k]).value for k in ('Total HT', 'Base 19 %', 'TVA 19 %', 'Timbre', 'Net TTC', 'Retenue à la source', 'Réglé', 'Reste dû')]
      == [2000.0, 2000.0, 380.0, 1.0, 2381.0, 35.7, 2381.0, 0.0],
      [ws.cell(ligne_f1, col[k]).value for k in ('Total HT', 'Base 19 %', 'TVA 19 %', 'Timbre', 'Net TTC', 'Retenue à la source', 'Réglé', 'Reste dû')])
ligne_av = next(i for i in range(2, ws.max_row + 1) if ws.cell(i, col['N° pièce']).value == b.doc(avg)['numero'])
check("journal des ventes : l'avoir est en négatif", ws.cell(ligne_av, col['Total HT']).value == -50.0 and ws.cell(ligne_av, col['Type']).value == 'Avoir')
check('journal des ventes : total = HT et TVA de la synthèse', ws.cell(ws.max_row, 1).value == 'Total' and m3(ws.cell(ws.max_row, col['Total HT']).value) == syn['vente']['ht']
      and m3(ws.cell(ws.max_row, col['Total TVA']).value) == syn['vente']['tva'], (ws.cell(ws.max_row, col['Total HT']).value, syn['vente']))
check('journal des ventes : facture annulée absente', all(ws.cell(i, col['N° pièce']).value != b.doc(f5)['numero'] for i in range(2, ws.max_row + 1)))
check('journal des ventes : dates et montants typés', ws.cell(ligne_f1, 1).is_date and ws.cell(ligne_f1, col['Total HT']).data_type == 'n')
ws = load_workbook(io.BytesIO(c.get(f'/exports/achats.xlsx?du={du}&au={au}').data)).active
check('journal des achats : total = synthèse', m3(ws.cell(ws.max_row, 6).value) == syn['achat']['ht'] and ws.cell(1, 4).value == 'Fournisseur', ws.cell(ws.max_row, 6).value)
ws = load_workbook(io.BytesIO(c.get(f'/exports/tva.xlsx?du={du}&au={au}').data)).active
check('état de TVA : dernière ligne = solde', ws.cell(ws.max_row, 1).value == ('TVA à payer' if syn['solde'] >= 0 else 'Crédit de TVA') and m3(ws.cell(ws.max_row, 4).value) == abs(syn['solde']),
      (ws.cell(ws.max_row, 1).value, ws.cell(ws.max_row, 4).value, syn['solde']))
ws = load_workbook(io.BytesIO(c.get(f'/exports/reglements.xlsx?du={du}&au={au}').data)).active
attendu = b.one("""SELECT COUNT(*) AS n,
                          COALESCE(SUM(r.montant) FILTER (WHERE d.type = 'facture'), 0) AS enc,
                          COALESCE(SUM(r.montant) FILTER (WHERE d.type = 'achat'), 0) AS dec
                   FROM reglements r JOIN documents d ON d.id = r.document_id WHERE r.date_reglement BETWEEN %s AND %s""", (du, au))
check('journal des règlements : nombre de lignes et totaux', ws.max_row == attendu['n'] + 2 and m3(ws.cell(ws.max_row, 8).value) == m3(attendu['enc'])
      and m3(ws.cell(ws.max_row, 9).value) == m3(attendu['dec']), (ws.max_row, attendu))
ws = load_workbook(io.BytesIO(c.get(f'/exports/retenues.xlsx?du={jour(-6)}&au={jour(-4)}').data)).active
check('export des retenues : 232.05 + 475 + 59.5 = 766.550', m3(ws.cell(ws.max_row, 10).value) == 766.55, ws.cell(ws.max_row, 10).value)
ws = load_workbook(io.BytesIO(c.get('/exports/echeancier.xlsx').data)).active
check("export de l'échéancier : reste dû total 1506", m3(ws.cell(ws.max_row, 10).value) == 1506.0, ws.cell(ws.max_row, 10).value)
wb = load_workbook(io.BytesIO(c.get(f'/exports/tout.xlsx?du={du}&au={au}').data))
check('classeur complet : 6 feuilles', wb.sheetnames == ['Journal des ventes', 'Journal des achats', 'État de TVA', 'Règlements', 'Retenues à la source', 'Échéancier'], wb.sheetnames)
r = c.get(f'/exports/ventes.csv?du={du}&au={au}')
csv_texte = r.data.decode('utf-8')
check('CSV : marque UTF-8, point-virgule, virgule décimale', r.data.startswith(b'\xef\xbb\xbf') and 'Date;N° pièce;Type;Client' in csv_texte and ';2381,000;' in csv_texte, csv_texte[:120])
check('CSV : téléchargement nommé', 'attachment' in r.headers['Content-Disposition'] and '.csv' in r.headers['Content-Disposition'])
check('export inconnu ou format interdit → 404', c.get('/exports/secret.xlsx').status_code == 404 and c.get('/exports/tout.csv').status_code == 404
      and c.get('/exports/ventes.exe').status_code == 404)
check('page des exports', c.get('/exports').status_code == 200)
check('exports notés dans le journal de sécurité', b.one("SELECT COUNT(*) n FROM journal WHERE action='Export'")['n'] >= 8)
# Un nom de client qui ressemble à une formule ne doit jamais devenir une formule dans Excel
post(c, '/clients/new', {'raison_sociale': '=HYPERLINK("http://pirate.example";"cliquez")', 'email': 'f@exemple.tn'})
piege = b.one("SELECT id FROM tiers WHERE raison_sociale LIKE '=HYPERLINK%%'")['id']
fp = creer('facture', piege, jour(0), [('=1+1', 1, 10, 19)])
ws = load_workbook(io.BytesIO(c.get(f'/exports/ventes.xlsx?du={du}&au={au}').data)).active
cellule = next(ws.cell(i, col['Client']) for i in range(2, ws.max_row + 1) if ws.cell(i, col['N° pièce']).value == b.doc(fp)['numero'])
check('Excel : nom de client « =HYPERLINK… » gardé comme texte', cellule.data_type == 's' and cellule.value.startswith('=HYPERLINK'), (cellule.data_type, cellule.value))
check("CSV : le même nom est précédé d'une apostrophe", "'=HYPERLINK" in c.get(f'/exports/ventes.csv?du={du}&au={au}').data.decode('utf-8'))
post(c, f'/documents/{fp}/annuler', {'annuler': '1'})

# ═══ 4. CATALOGUE D'ARTICLES ═══
post(c, '/articles/new', {'designation': 'Switch 24 ports', 'reference': 'SW24', 'prix_vente': '620', 'prix_achat': '480,500', 'tva': '19', 'unite': 'pièce', 'actif': 'on'})
post(c, '/articles/new', {'designation': 'Formation (la journée)', 'prix_vente': '250', 'prix_achat': '0', 'tva': '7', 'actif': 'on'})
post(c, '/articles/new', {'designation': 'Ancien modèle', 'prix_vente': '99', 'tva': '19'})
r = post(c, '/articles/new', {'designation': '  ', 'prix_vente': '10'})
check('article sans désignation refusé', 'désignation est obligatoire' in message(c, r) and b.one("SELECT COUNT(*) n FROM articles")['n'] == 3)
sw = b.one("SELECT * FROM articles WHERE reference='SW24'")
check('article enregistré (virgule décimale acceptée)', (sw['prix_vente'], sw['prix_achat'], sw['tva'], sw['actif']) == (620.0, 480.5, 19.0, True), sw)
t = c.get('/articles').text
check('liste du catalogue', 'Switch 24 ports' in t and 'Formation (la journée)' in t and 'Masqué' in t)
t = c.get('/articles?q=sw24').text
check('recherche dans le catalogue', 'Switch 24 ports' in t and 'Formation' not in t)
check("recherche avec caractères spéciaux sans erreur", c.get("/articles?q=%25'%3B--").status_code == 200)
t = c.get('/documents/new?type=facture').text
check('saisie de facture : catalogue proposé au prix de vente', '"d": "Switch 24 ports"' in t and '"pu": 620.0' in t and 'list="catalogue"' in t and 'Ancien modèle' not in t)
t = c.get('/documents/new?type=achat').text
check("saisie d'achat : catalogue proposé au prix d'achat", '"pu": 480.5' in t)
post(c, f"/articles/{sw['id']}/edit", {'designation': 'Switch 24 ports Gigabit', 'reference': 'SW24', 'prix_vente': '650', 'prix_achat': '480.5', 'tva': '19', 'actif': 'on'})
check('article modifié', b.one("SELECT designation, prix_vente FROM articles WHERE id=%s", (sw['id'],)) == {'designation': 'Switch 24 ports Gigabit', 'prix_vente': 650.0})
check("formulaire d'article", c.get(f"/articles/{sw['id']}/edit").status_code == 200 and c.get('/articles/new').status_code == 200)
vieux = b.one("SELECT id FROM articles WHERE designation='Ancien modèle'")['id']
post(c, f'/articles/{vieux}/delete')
check('article supprimé du catalogue', b.one("SELECT COUNT(*) n FROM articles")['n'] == 2)
# Retour sur une fiche supprimée (flèche « Précédent » du navigateur) : retour à sa liste, avec un mot d'explication
r = c.get(f'/articles/{vieux}/edit')
check('article supprimé revisité : retour au catalogue, avec son nom',
      r.headers.get('Location') == '/articles'
      and '<div class="flash warning">Article « Ancien modèle » : cette fiche a été supprimée. Vous voici de retour à la liste.</div>' in message(c, r),
      (r.status_code, r.headers.get('Location')))
post(c, '/clients/new', {'raison_sociale': 'Client <de passage> & Cie'})
passage = b.one("SELECT id FROM tiers WHERE raison_sociale LIKE 'Client <de passage>%%'")['id']
check('client sans document supprimé', 'Client supprimé.' in message(c, post(c, f'/clients/{passage}/delete')) and b.one("SELECT COUNT(*) n FROM tiers WHERE id=%s", (passage,))['n'] == 0)
t = [message(c, c.get(f'/clients/{passage}{suite}')) for suite in ('/edit', '/releve')]
check('client supprimé revisité (fiche, relevé) : retour à la liste des clients ; son nom est écrit tel quel, sans être interprété',
      all('<div class="flash warning">Client « Client &lt;de passage&gt; &amp; Cie » : cette fiche a été supprimée. Vous voici de retour à la liste.</div>' in x
          and '<title>Clients' in x for x in t)
      and c.get(f'/fournisseurs/{passage}/edit').status_code == 404,
      [(re.findall(r'<title>[^<]*', x), re.findall(r'<div class="flash[^>]*>[^<]*', x)) for x in t])
# Seules les dernières suppressions sont retenues (la session reste légère) : au-delà, la page « introuvable »
passagers = []
for i in range(7):
    post(c, '/articles/new', {'designation': f'Article de passage {i}', 'prix_vente': '1', 'tva': '19', 'actif': 'on'})
    passagers.append(b.one("SELECT id FROM articles WHERE designation=%s", (f'Article de passage {i}',))['id'])
    post(c, f'/articles/{passagers[-1]}/delete')
with c.session_transaction() as memoire:
    retenues = memoire.get('supprimes')
check('mémoire des suppressions : six fiches au plus, les plus récentes',
      [s[0] for s in retenues] == [f'/articles/{a}' for a in passagers[1:]] and all(len(s) == 3 and len(s[2]) <= 70 for s in retenues)
      and c.get(f'/articles/{passagers[0]}/edit').status_code == 404 and 'href="/articles">← Articles</a>' in c.get(f'/articles/{passagers[0]}/edit').text
      and c.get(f'/articles/{passagers[1]}/edit').headers.get('Location') == '/articles'
      and c.get(f'/articles/{vieux}/edit').status_code == 404, retenues)
check('catalogue inchangé par ces essais', b.one("SELECT COUNT(*) n FROM articles")['n'] == 2)
# Formulaire refusé : jamais une page en réponse à son envoi (la flèche « Précédent » y ramènerait plus tard, et le
# navigateur demanderait « Renvoyer le formulaire ? »). Retour au formulaire, message affiché, saisie rendue une fois.
r = post(c, '/clients/new', {'raison_sociale': 'Client « à corriger »', 'email': 'pas-une-adresse', 'tel': '71 000 111',
                             'notes': 'Note gardée', 'rs_taux': '1.5', 'sans_relance': 'on'})
t = c.get(r.headers.get('Location', '/')).text
check('fiche client refusée (e-mail invalide) : retour au formulaire, message affiché, saisie rendue telle quelle',
      r.status_code == 303 and r.headers['Location'] == '/clients/new' and 'Adresse e-mail invalide' in t
      and 'name="raison_sociale" value="Client « à corriger »"' in t and 'name="email" value="pas-une-adresse"' in t
      and 'name="tel" value="71 000 111"' in t and '>Note gardée</textarea>' in t and 'name="rs_taux" value="1.5"' in t
      and 'name="sans_relance" checked' in t and '<h2>Nouveau client</h2>' in t
      and b.one("SELECT COUNT(*) n FROM tiers WHERE raison_sociale LIKE %s", ('Client « à corriger%',))['n'] == 0,
      (r.status_code, r.headers.get('Location'), re.findall(r'<div class="flash[^>]*>[^<]*', t)))
t = c.get('/clients/new').text
check("… la saisie gardée ne sert qu'une fois : le formulaire suivant est vide",
      'name="raison_sociale" value=""' in t and 'pas-une-adresse' not in t and 'name="sans_relance" checked' not in t)
r = post(c, f'/clients/{ALPHA}/edit', {'raison_sociale': 'Alpha renommé', 'email': 'encore@faux@adresse'})
t, t2 = c.get(r.headers.get('Location', '/')).text, c.get(f'/clients/{ALPHA}/edit').text
check('fiche client modifiée puis refusée : la saisie est rendue à la place des valeurs enregistrées, qui ne changent pas',
      r.status_code == 303 and r.headers['Location'] == f'/clients/{ALPHA}/edit' and 'name="raison_sociale" value="Alpha renommé"' in t
      and '<h2>Modifier le client</h2>' in t and 'Alpha renommé' not in t2
      and b.one("SELECT COUNT(*) n FROM tiers WHERE raison_sociale = 'Alpha renommé'")['n'] == 0, r.headers.get('Location'))
r = post(c, '/clients/new', {'raison_sociale': '', 'adresse': 'Adresse gardée', 'notes': 'n' * 5000})
t = c.get(r.headers.get('Location', '/')).text
check('fiche refusée avec un champ très long : il est laissé (la session reste légère), les autres sont rendus',
      r.status_code == 303 and 'La raison sociale est obligatoire.' in t and '>Adresse gardée</textarea>' in t and 'n' * 50 not in t)
import base64  # noqa: E402
bruit = base64.b64encode(os.urandom(1050)).decode()          # 1 400 caractères qui ne se resserrent pas
r = post(c, '/clients/new', {'raison_sociale': '', 'notes': bruit})
temoin = c.get_cookie('facturna_session')
t = c.get('/clients/new').text
check('fiche refusée pleine de texte qui ne se resserre pas : gardée et rendue, la session tient toujours dans son cookie (moins de 4 000 octets)',
      r.status_code == 303 and temoin is not None and len(temoin.value) < 4000 and bruit in t
      and c.get('/').status_code == 200, len(temoin.value) if temoin else None)
r = post(c, '/articles/new', {'designation': ' ', 'reference': 'REF-9', 'prix_vente': '12.5', 'prix_achat': '7', 'tva': '7', 'unite': 'heure'})
t = c.get(r.headers.get('Location', '/')).text
check('article refusé (désignation vide) : retour au formulaire, message affiché, saisie rendue (référence, prix, TVA, unité, case décochée)',
      r.status_code == 303 and r.headers['Location'] == '/articles/new' and 'La désignation est obligatoire.' in t
      and 'name="reference" value="REF-9"' in t and 'name="prix_vente" value="12.500"' in t and 'name="prix_achat" value="7.000"' in t
      and re.search(r'<option value="7(\.0)?" selected>', t) is not None and 'name="unite" value="heure"' in t
      and 'name="actif" checked' not in t and '<h2>Nouvel article ou service</h2>' in t
      and b.one("SELECT COUNT(*) n FROM articles")['n'] == 2, (r.status_code, r.headers.get('Location')))
t = c.get('/articles/new').text
check('nouvel article, sans saisie à rendre : formulaire vide, 19 % et « proposé » cochés comme avant',
      'name="designation" value=""' in t and re.search(r'<option value="19(\.0)?" selected>', t) is not None and 'name="actif" checked' in t
      and 'name="prix_vente" value="0.000"' in t)
r = post(c, f"/articles/{sw['id']}/edit", {'designation': '', 'reference': 'SW24-BIS', 'prix_vente': '700', 'tva': '19', 'actif': 'on'})
t = c.get(r.headers.get('Location', '/')).text
check("article modifié puis refusé : la saisie est rendue, l'article enregistré ne change pas",
      r.status_code == 303 and r.headers['Location'] == f"/articles/{sw['id']}/edit" and 'name="reference" value="SW24-BIS"' in t
      and 'name="prix_vente" value="700.000"' in t and "<h2>Modifier l&#39;article</h2>" in t
      and b.one("SELECT reference, prix_vente FROM articles WHERE id=%s", (sw['id'],)) == {'reference': 'SW24', 'prix_vente': 650.0}, t[t.find('<h2>'):][:80])

# ═══ 5. BONS DE COMMANDE ET DE LIVRAISON ═══
avant = contexte(A.synthese, J - timedelta(days=200), J)
dv = creer('devis', ALPHA, jour(0), [('Switch 24 ports Gigabit', 2, 650, 19), ('Formation (la journée)', 1, 250, 7)], notes='Projet réseau')
bc = doc_id(post(c, f'/documents/{dv}/transformer/commande'))
bl = doc_id(post(c, f'/documents/{bc}/transformer/livraison'))
fc = doc_id(post(c, f'/documents/{bl}/transformer/facture'))
num = {k: b.doc(v)['numero'] for k, v in (('dv', dv), ('bc', bc), ('bl', bl), ('fc', fc))}
check('chaîne devis → commande → livraison → facture : numéros', (num['dv'], num['bc'], num['bl']) == (f'DEV-{AN}-0001', f'BC-{AN}-0001', f'BL-{AN}-0001') and num['fc'].startswith(f'FA-{AN}-'), num)
check('chaîne : chaque document garde son origine', (b.doc(bc)['origine_id'], b.doc(bl)['origine_id'], b.doc(fc)['origine_id']) == (dv, bc, bl))
check('chaîne : les documents sources sont « traités »', [b.doc(x)['statut'] for x in (dv, bc, bl)] == ['valide'] * 3 and A.vues_documents.etat(b.doc(bc)) == ('valide', 'Traité'))
d = b.doc(fc)
# 2 × 650 = 1300 à 19 % → 247 ; 250 à 7 % → 17,5 ; TTC 1814,5 ; timbre 1 → 1815,5
check('facture issue de la chaîne : lignes, notes, timbre et retenue du client', (m3(d['total_ht']), m3(d['total_net']), d['notes'], d['rs_taux']) == (1550.0, 1815.5, 'Projet réseau', 1.5),
      (d['total_ht'], d['total_net'], d['notes'], d['rs_taux']))
check('bon de livraison : sans timbre', b.doc(bl)['timbre'] == 0)
apres = contexte(A.synthese, J - timedelta(days=200), J)
check('les bons ne changent pas la TVA ; seule la facture compte', m3(apres['vente']['ht'] - avant['vente']['ht']) == 1550.0 and m3(apres['vente']['tva'] - avant['vente']['tva']) == 264.5,
      (apres['vente'], avant['vente']))
t = c.get(f'/documents/{bl}/pdf').text
check('bon de livraison imprimé sans prix, avec « reçu par »', 'Bon de livraison' in t and 'Reçu par' in t and 'Livré à :' in t and '650.000' not in t and 'Net à payer' not in t and 'P.U. HT' not in t)
t = c.get(f'/documents/{bl}/pdf?prix=1').text
check('bon de livraison avec prix sur demande', '650.000' in t and 'P.U. HT' in t)
t = c.get(f'/documents/{bc}/pdf').text
check('bon de commande client imprimable', 'Bon de commande' in t and 'Total TTC' in t and '1 814.500' in t)
t = c.get(f'/documents/{bc}').text
check('fiche : documents liés affichés', num['dv'] in t and num['bl'] in t and 'Créé à partir de' in t and 'Documents liés' in t)
check('transformations interdites → 400', post(c, f'/documents/{bl}/transformer/commande').status_code == 400 and post(c, f'/documents/{fc}/transformer/devis').status_code == 400
      and post(c, f'/documents/{dv}/transformer/achat').status_code == 400)
post(c, '/parametres', {'raison_sociale': 'D-Technology', 'matricule_fiscal': '1234567A/A/M/000', 'adresse': '12 rue du Lac, Tunis', 'email': 'contact@exemple.tn',
                        'tel': '+216 71 000 000', 'rib': 'Banque — 08 000 000123', 'timbre': '1.000', 'exercice_courant': AN, 'prefix_livraison': 'LIV-x!'})
check('préfixe du bon de livraison modifiable (nettoyé)', b.one("SELECT prefix_livraison p FROM societe")['p'] == 'LIVx'
      and f'LIVx-{AN}-0002' in c.get('/documents/new?type=livraison').text)

# Bon de commande fournisseur → facture d'achat (le numéro du fournisseur reste à saisir)
bcf = creer('commande_achat', BETA, jour(0), [('Switch 24 ports Gigabit', 5, 480.5, 19)], notes='Livraison sous 8 jours')
check('bon de commande fournisseur numéroté', b.doc(bcf)['numero'] == f'BCF-{AN}-0001')
t = c.get(f'/documents/{bcf}/pdf').text
check('bon de commande fournisseur imprimable', 'Bon de commande fournisseur' in t and 'Fournisseur :' in t and 'Fournisseur Beta' in t and 'Informations de paiement' not in t)
r = post(c, f'/documents/{bcf}/transformer/achat')
check("vers la facture d'achat : passage par la saisie", r.status_code == 302 and r.headers['Location'] == f'/documents/new?type=achat&depuis={bcf}')
t = c.get(r.headers['Location']).text
check("saisie de la facture d'achat préremplie", 'Switch 24 ports Gigabit' in t and 'value="480.500"' in t and re.search(r'<option value="%d"[^>]*selected' % BETA, t) is not None
      and f'name="origine_id" value="{bcf}"' in t and 'Livraison sous 8 jours' in t)
fa_achat = creer('achat', BETA, jour(0), [('Switch 24 ports Gigabit', 5, 480.5, 19)], numero='FB-102', origine_id=str(bcf))
check("facture d'achat rattachée au bon de commande, qui devient « traité »", b.doc(fa_achat)['origine_id'] == bcf and b.doc(bcf)['statut'] == 'valide')
check('origine incohérente ignorée', b.doc(creer('devis', ALPHA, jour(0), [('X', 1, 1, 19)], origine_id=str(fc)))['origine_id'] is None)
for t_ in ('commande', 'livraison', 'commande_achat'):
    check(f'liste des {t_}', c.get(f'/documents?type={t_}').status_code == 200 and c.get(f'/documents?type={t_}&statut=valide').status_code == 200)

# ═══ 7. PIÈCES JOINTES ═══
PDF = b'%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n'
PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 64
envoi = lambda did, *fich: post(c, f'/documents/{did}/pieces', {'pieces': [(io.BytesIO(d), n) for n, d in fich]}, content_type='multipart/form-data')
r = envoi(a1, ('facture FB-100.pdf', PDF))
p = b.one("SELECT id, nom, mime, taille, ajoute_par FROM pieces WHERE document_id=%s", (a1,))
check('facture du fournisseur jointe', p is not None and (p['nom'], p['mime'], p['taille'], p['ajoute_par']) == ('facture FB-100.pdf', 'application/pdf', len(PDF), 'admin'), p)
t = c.get(f'/documents/{a1}').text
check('pièce affichée sur la fiche', 'facture FB-100.pdf' in t and f'/pieces/{p["id"]}' in t)
r = c.get(f'/pieces/{p["id"]}')
check('pièce consultable, contenu identique', r.status_code == 200 and r.data == PDF and r.mimetype == 'application/pdf' and 'inline' in r.headers['Content-Disposition']
      and r.headers.get('X-Content-Type-Options') == 'nosniff', r.headers.get('Content-Disposition'))
check('pièce téléchargeable', 'attachment' in c.get(f'/pieces/{p["id"]}?dl=1').headers['Content-Disposition'])
check('pièce inaccessible sans connexion', A.app.test_client().get(f'/pieces/{p["id"]}').status_code == 302)
r = envoi(a1, ('virus.pdf', b'MZ\x90\x00' + b'\x00' * 50), ('page.html', b'<html><script>alert(1)</script>'), ('dessin.svg', b'<svg xmlns="http://www.w3.org/2000/svg"/>'), ('vide.pdf', b''))
t = message(c, r)
check('exécutable, HTML, SVG et fichier vide refusés', b.one("SELECT COUNT(*) n FROM pieces WHERE document_id=%s", (a1,))['n'] == 1 and t.count('refusé') >= 4)
r = envoi(a1, ('../../etc/passwd.png', PNG), ('فاتورة.jpeg', b'\xff\xd8\xff\xe0' + b'\x00' * 20))
noms = [x['nom'] for x in b.rows("SELECT nom FROM pieces WHERE document_id=%s ORDER BY id", (a1,))]
check('noms de fichiers nettoyés, extension réelle', noms == ['facture FB-100.pdf', 'passwd.png', 'فاتورة.jpg'], noms)
r = envoi(a1, ('gros.pdf', b'%PDF-1.4' + b'0' * (10 * 1024 * 1024)))
check('fichier de plus de 10 Mo refusé', 'dépasse 10 Mo' in message(c, r) and b.one("SELECT COUNT(*) n FROM pieces WHERE document_id=%s", (a1,))['n'] == 3)
r = envoi(a1, ('a.pdf', b'%PDF-1.4' + b'0' * (9 * 1024 * 1024)), ('b.pdf', b'%PDF-1.4' + b'0' * (9 * 1024 * 1024)))
check('envoi de plus de 16 Mo : refus propre', r.status_code == 302 and 'trop volumineux' in c.get('/').text and b.one("SELECT COUNT(*) n FROM pieces WHERE document_id=%s", (a1,))['n'] == 3, r.status_code)
# À la saisie d'une facture d'achat
data = {'type': 'achat', 'client_id': BETA, 'exercice': AN, 'date_doc': jour(0), 'numero': 'FB-103', 'desc_0': 'Avec scan', 'qte_0': '1', 'pu_0': '10', 'tva_0': '19',
        'pieces': [(io.BytesIO(PNG), 'scan.png'), (io.BytesIO(PDF), 'bon.pdf')]}
a3 = doc_id(post(c, '/documents/new', data, content_type='multipart/form-data'))
check('pièces jointes dès la saisie de la facture', b.one("SELECT COUNT(*) n FROM pieces WHERE document_id=%s", (a3,))['n'] == 2)
r = envoi(a3, *[(f'p{i}.png', PNG) for i in range(20)])
check('20 pièces au maximum par document', b.one("SELECT COUNT(*) n FROM pieces WHERE document_id=%s", (a3,))['n'] == 20 and 'au maximum' in message(c, r))
pid = b.one("SELECT id FROM pieces WHERE document_id=%s ORDER BY id LIMIT 1", (a3,))['id']
post(c, f'/pieces/{pid}/delete')
check('pièce supprimée', b.one("SELECT COUNT(*) n FROM pieces WHERE document_id=%s", (a3,))['n'] == 19)
post(c, f'/documents/{a3}/delete')
check('supprimer le document supprime ses pièces', b.one("SELECT COUNT(*) n FROM pieces WHERE document_id=%s", (a3,))['n'] == 0 and b.doc(a3) is None)
check('pièce inexistante → 404', c.get('/pieces/999999').status_code == 404)
# Compte en lecture seule : consulte, n'ajoute pas
post(c, '/utilisateurs/new', {'username': 'lina', 'role': 'lecture', 'password': 'Lecture-Code-11', 'confirmation': 'Lecture-Code-11'})
post(c, '/utilisateurs/new', {'username': 'sami', 'role': 'utilisateur', 'password': 'Saisie-Code-22', 'confirmation': 'Saisie-Code-22'})
b.sql("UPDATE users SET doit_changer = FALSE")
lec, usr = b.client('lina', 'Lecture-Code-11'), b.client('sami', 'Saisie-Code-22')
check('lecture seule : consulte pièce, relevé, export', lec.get(f'/pieces/{p["id"]}').status_code == 200 and lec.get(f'/clients/{GAMMA}/releve').status_code == 200
      and lec.get(f'/exports/ventes.xlsx?du={du}&au={au}').status_code == 200)
post(lec, f'/documents/{a1}/pieces', {'pieces': [(io.BytesIO(PDF), 'x.pdf')]}, content_type='multipart/form-data')
post(lec, f'/documents/{e1}/reglements', {'montant': '10', 'mode': 'especes'})
post(lec, '/articles/new', {'designation': 'Interdit'})
post(lec, f'/documents/{e1}/envoyer', {'a': 'x@exemple.tn'})
check('lecture seule : ni pièce, ni règlement, ni article, ni e-mail', b.one("SELECT COUNT(*) n FROM pieces WHERE document_id=%s", (a1,))['n'] == 3
      and m3(b.doc(e1)['regle']) == 0 and b.one("SELECT COUNT(*) n FROM articles WHERE designation='Interdit'")['n'] == 0 and b.one("SELECT COUNT(*) n FROM envois")['n'] == 0)

# ═══ 6. E-MAILS ET RELANCES ═══
class Boite:
    def __init__(self):
        self.recus = []

    async def handle_DATA(self, serveur, session, enveloppe):
        self.recus.append(enveloppe)
        return '250 Message accepté'

    def dernier(self):
        e = self.recus[-1]
        return e, email.message_from_bytes(e.content, policy=email.policy.default)


with socket.socket() as s:
    s.bind(('127.0.0.1', 0))
    PORT = s.getsockname()[1]
boite = Boite()
smtp = Controller(boite, hostname='127.0.0.1', port=PORT)
smtp.start()

t = c.get(f'/documents/{e1}').text
check("sans réglage : l'envoi renvoie vers les paramètres", "n'est pas encore configuré" in t.replace('&#39;', "'"))
r = post(c, f'/documents/{e1}/envoyer', {'a': 'gamma@exemple.tn'})
check('envoi refusé tant que le serveur est absent', 'pas configuré' in message(c, r) and not boite.recus)
REGLAGES = {'smtp_host': '127.0.0.1', 'smtp_port': str(PORT), 'smtp_securite': 'aucune', 'smtp_user': '', 'smtp_password': 'secret-smtp-123',
            'email_expediteur': 'facturation@exemple.tn', 'email_copie': 'archive@exemple.tn',
            'relance_delai': '7', 'relance_intervalle': '15', 'relance_max': '2'}
post(c, '/parametres/email', REGLAGES)
soc = b.one("SELECT smtp_host, smtp_port, smtp_password, email_copie, relance_active FROM societe")
check("réglages d'e-mail enregistrés", (soc['smtp_host'], soc['smtp_port'], soc['email_copie'], soc['relance_active']) == ('127.0.0.1', PORT, 'archive@exemple.tn', False), soc)
t = c.get('/parametres').text
check('mot de passe du serveur jamais réaffiché', 'secret-smtp-123' not in t and 'inchangé' in t)
post(c, '/parametres/email', dict(REGLAGES, smtp_password=''))
check('mot de passe conservé quand le champ reste vide', b.one("SELECT smtp_password p FROM societe")['p'] == 'secret-smtp-123')
r = post(c, '/parametres/email', dict(REGLAGES, email_copie='pas une adresse'))
check('adresse de copie invalide refusée', 'invalide' in message(c, r) and b.one("SELECT email_copie e FROM societe")['e'] == 'archive@exemple.tn')
r = post(c, '/parametres/email', dict(REGLAGES, smtp_host='smtp.exemple.tn; rm -rf /'))
check('nom de serveur invalide refusé', b.one("SELECT smtp_host h FROM societe")['h'] == '127.0.0.1')
check("réglages d'e-mail réservés à l'administrateur", post(usr, '/parametres/email', dict(REGLAGES, smtp_host='pirate.example')).status_code == 302
      and b.one("SELECT smtp_host h FROM societe")['h'] == '127.0.0.1')

r = post(c, '/parametres/email-test', {'a': 'moi@exemple.tn'})
env, msg = boite.dernier()
check("message d'essai reçu", 'envoyé à moi@exemple.tn' in message(c, r) and env.rcpt_tos == ['moi@exemple.tn'] and 'Essai' in msg['Subject']
      and 'facturation@exemple.tn' in msg['From'] and 'D-Technology' in msg['From'], (env.rcpt_tos, msg['Subject'], msg['From']))

# « Enregistrer et envoyer un essai » : un seul bouton, dans le formulaire des réglages. Autrefois l'essai était un
# formulaire à part qui n'utilisait que les réglages déjà enregistrés : un mot de passe tapé puis essayé sans avoir
# d'abord cliqué « Enregistrer » était ignoré sans prévenir, et le serveur répondait « mot de passe refusé ».
import html  # noqa: E402
from outils import serveur_auth  # noqa: E402
lire = lambda r: html.unescape(message(c, r))   # noqa: E731
t = c.get('/parametres').text
check('paramètres : essai dans le formulaire des réglages, « Enregistrer » restant le bouton par défaut',
      t.index("Enregistrer les réglages d'e-mail") < t.index('name="essai" value="1"') and 'name="essai_a"' in t
      and 'action="/parametres/email-test"' not in t and 'Afficher la saisie' in t and 'pas celui de Facturna' in t)
n_avant = len(boite.recus)
r = post(c, '/parametres/email', dict(REGLAGES, smtp_password='', essai='1', essai_a='moi@exemple.tn'))
t = lire(r)
check('« Enregistrer et envoyer un essai » : réglages enregistrés puis message envoyé',
      "Réglages d'envoi des e-mails enregistrés" in t and 'envoyé à moi@exemple.tn' in t and len(boite.recus) == n_avant + 1, t[:300])
r = post(c, '/parametres/email', dict(REGLAGES, smtp_password='', essai_a='moi@exemple.tn'))
check("« Enregistrer » seul n'envoie rien, même avec une adresse d'essai remplie", len(boite.recus) == n_avant + 1 and 'envoyé à' not in lire(r))
r = post(c, '/parametres/email', dict(REGLAGES, smtp_password='', essai='1', essai_a='pas une adresse'))
t = lire(r)                                     # une seule lecture : la page suivante n'a plus les messages
check("essai vers une adresse invalide : refusé, réglages tout de même enregistrés", 'invalide' in t and 'enregistrés' in t, t[:300])

ctl, boite_auth, port_auth = serveur_auth('boite@exemple.tn', 'Nouveau-Code-é9')
AUTH = dict(REGLAGES, smtp_port=str(port_auth), smtp_user='boite@exemple.tn', essai='1', essai_a='moi@exemple.tn')
try:
    r = post(c, '/parametres/email', dict(AUTH, smtp_password='Nouveau-Code-é9'))
    t = lire(r)
    check("mot de passe tapé puis « Enregistrer et envoyer un essai » : enregistré et utilisé aussitôt (accents compris)",
          'envoyé à moi@exemple.tn' in t and len(boite_auth.recus) == 1
          and boite_auth.presentes[-1][1:] == (b'boite@exemple.tn', 'Nouveau-Code-é9'.encode())
          and b.one("SELECT smtp_password p FROM societe")['p'] == 'Nouveau-Code-é9', (t[:300], boite_auth.presentes))
    r = post(c, '/parametres/email', dict(AUTH, smtp_password='Code-Faux-77'))
    t = lire(r)
    dernier = b.one("SELECT ok, erreur FROM envois WHERE genre = 'test' ORDER BY id DESC LIMIT 1")
    check("mot de passe refusé : la réponse du serveur est montrée avec le conseil, et notée dans l'historique",
          "Essai non envoyé : Identifiant ou mot de passe refusé par le serveur d'envoi (« 535 " in t and 'pas celui de Facturna' in t
          and dernier['ok'] is False and dernier['erreur'].startswith('Identifiant ou mot de passe refusé'), (t[:400], dernier))
finally:
    ctl.stop()
post(c, '/parametres/email', REGLAGES)          # retour au serveur sans mot de passe des essais suivants
check('réglages remis pour la suite des essais', b.one("SELECT smtp_port p, smtp_user u, smtp_password m FROM societe")
      == {'p': PORT, 'u': '', 'm': 'secret-smtp-123'})

# Envoi d'une facture avec son PDF
n_avant = len(boite.recus)
r = post(c, f'/documents/{e1}/envoyer', {'a': 'gamma@exemple.tn; compta@gamma.tn', 'objet': 'Votre facture', 'message': 'Bonjour,\nci-joint.', 'copie': 'on'})
env, msg = boite.dernier()
pj = list(msg.iter_attachments())
check('facture envoyée : destinataires et copie cachée', len(boite.recus) == n_avant + 1 and sorted(env.rcpt_tos) == ['archive@exemple.tn', 'compta@gamma.tn', 'gamma@exemple.tn']
      and 'archive' not in str(msg['To']) and msg['Bcc'] is None, (env.rcpt_tos, msg['To']))
check('facture envoyée : objet, message, réponse à', msg['Subject'] == 'Votre facture' and 'ci-joint' in msg.get_body().get_content() and msg['Reply-To'] == 'contact@exemple.tn')
pdf_e1 = pj[0].get_content() if pj else b''
check('facture envoyée : PDF joint et nommé', len(pj) == 1 and pj[0].get_content_type() == 'application/pdf' and pj[0].get_filename() == f"Facture-{b.doc(e1)['numero']}.pdf"
      and pdf_e1[:5] == b'%PDF-', [x.get_filename() for x in pj])
lecteur = PdfReader(io.BytesIO(pdf_e1))
texte = lecteur.pages[0].extract_text()
boite_page = lecteur.pages[0].mediabox
check('PDF : une page A4, à la taille exacte (210 × 297 mm, soit 595,276 × 841,89 points)',
      len(lecteur.pages) == 1 and abs(float(boite_page.width) - 595.276) < 0.01 and abs(float(boite_page.height) - 841.89) < 0.01, (len(lecteur.pages), boite_page))
check('PDF : contenu de la facture', b.doc(e1)['numero'] in texte and 'Client Gamma' in texte and '191.000' in texte and 'Ancienne prestation' in texte, texte[:300])
check('envoi noté sur la fiche et dans le journal', 'gamma@exemple.tn' in c.get(f'/documents/{e1}').text and b.one("SELECT COUNT(*) n FROM envois WHERE document_id=%s AND ok", (e1,))['n'] == 1
      and b.one("SELECT COUNT(*) n FROM journal WHERE action='E-mail'")['n'] == 1)
# Modèle par défaut : objet et message proposés
t = c.get(f'/documents/{e1}').text
check('message proposé par défaut', f"Facture n° {b.doc(e1)['numero']} — D-Technology" in t and 'Veuillez trouver ci-joint notre facture' in t and '1 191.000 TND' in t)
# Adresses invalides et tentative d'injection d'en-tête
n_avant = len(boite.recus)
r = post(c, f'/documents/{e1}/envoyer', {'a': 'pas-une-adresse'})
check('adresse invalide : rien ne part', 'invalide' in message(c, r) and len(boite.recus) == n_avant)
r = post(c, f'/documents/{e1}/envoyer', {'a': 'gamma@exemple.tn', 'objet': 'Sujet\r\nBcc: pirate@pirate.example\r\nX-Pirate: 1', 'message': 'x'})
env, msg = boite.dernier()
check("injection d'en-tête neutralisée", env.rcpt_tos == ['gamma@exemple.tn'] and msg['X-Pirate'] is None and msg['Bcc'] is None and '\n' not in msg['Subject'], (env.rcpt_tos, msg['Subject']))
check("un achat ne s'envoie pas", 'non émis' in message(c, post(c, f'/documents/{a1}/envoyer', {'a': 'beta@exemple.tn'})).replace('n&#39;est pas émis', 'non émis'))
# PDF téléchargé, facture en arabe, bon de livraison
r = c.get(f'/documents/{e1}/fichier.pdf')
check('PDF téléchargeable depuis la fiche', r.status_code == 200 and r.mimetype == 'application/pdf' and r.data[:5] == b'%PDF-' and 'attachment' in r.headers['Content-Disposition'])
post(c, f'/documents/{e3}/edit', {'type': 'facture', 'client_id': GAMMA, 'exercice': AN, 'date_doc': jour(0), 'avec_timbre': 'on', 'langue': 'ar',
                                  'desc_0': 'Prestation récente', 'qte_0': '1', 'pu_0': '200', 'tva_0': '7'})
r = c.get(f'/documents/{e3}/fichier.pdf')
texte = PdfReader(io.BytesIO(r.data)).pages[0].extract_text()
check('français seulement : le PDF est en français même si « arabe » est demandé', r.status_code == 200 and 'FACTURÉ À' in texte.upper() and 'NET À PAYER' in texte.upper()
      and not re.search('[\u0600-\u06FF]', texte) and b.one("SELECT langue FROM documents WHERE id=%s", (e3,))['langue'] == 'fr', texte[:200])
r = c.get(f'/documents/{bl}/fichier.pdf')
texte = PdfReader(io.BytesIO(r.data)).pages[0].extract_text()
check('PDF du bon de livraison : sans prix', 'Switch 24 ports Gigabit' in texte and '650.000' not in texte and 'P.U.' not in texte
      and 'reçupar' in texte.lower().replace(' ', ''), texte[:300])
# Mise en page : une facture courante tient sur une page, une longue passe proprement sur deux
f6 = creer('facture', ALPHA, jour(0), [(f'Prestation numéro {i + 1}', 1, 100 + i, 7 if i % 2 else 19) for i in range(6)],
           avec_timbre='on', rs_taux='1.5', notes='Objet : contrat annuel de maintenance.')
lecteur = PdfReader(io.BytesIO(c.get(f'/documents/{f6}/fichier.pdf').data))
texte = lecteur.pages[0].extract_text()
check('PDF : 6 lignes, 2 taux de TVA, retenue et notes sur une seule page', len(lecteur.pages) == 1, len(lecteur.pages))
check('PDF : retenue et montant en lettres présents', 'Retenue à la source 1.5 %' in texte and 'après retenue' in texte and 'dinars' in texte, texte[-400:])
pages_f6 = list(lecteur.pages)
f30 = creer('facture', ALPHA, jour(0), [(f'Ligne {i + 1}', 1, 10, 19) for i in range(30)], avec_timbre='on')
lecteur = PdfReader(io.BytesIO(c.get(f'/documents/{f30}/fichier.pdf').data))
texte = '\n'.join(pg.extract_text() for pg in lecteur.pages)
check('PDF : 30 lignes sur deux pages, aucune ligne perdue', len(lecteur.pages) == 2 and all(f'Ligne {i + 1}\n' in texte or f'Ligne {i + 1} ' in texte for i in range(30)), len(lecteur.pages))
pages_f30 = list(lecteur.pages)

# ── Feuille A4 exacte : 210 × 297 mm, habillée d'un bord à l'autre, sur chaque page ──
from outils import bande_pdf, taille_pdf, textes_pdf  # noqa: E402
OLIVE_PDF, CREME_PDF = (58, 64, 48), (248, 242, 233)
ZONE_PIED = (266.2, 283)          # entre la fin permise du contenu et les textes du pied de page : rien ne doit s'y écrire


def exacte(page):
    largeur, hauteur = taille_pdf(page)
    return abs(largeur - 210) < 0.005 and abs(hauteur - 297) < 0.005


def habillee(page, premiere):
    """Fond crème sur toute la feuille ; olive du pied de page jusqu'au bord bas et aux deux côtés ;
    olive de l'en-tête depuis le bord haut, sur la première page seulement."""
    fond, pied, tete = bande_pdf(page, CREME_PDF), bande_pdf(page, OLIVE_PDF, haut_mini=250), bande_pdf(page, OLIVE_PDF, haut_maxi=1)
    return bool(fond and fond[0] <= 0.01 and fond[1] <= 0.01 and fond[2] >= 210 and fond[3] >= 297
                and pied and pied[0] <= 0.01 and 265 < pied[1] < 272 and pied[2] >= 210 and pied[3] >= 297
                and ((tete and tete[0] <= 0.01 and tete[1] <= 0.01 and tete[2] >= 210) if premiere else tete is None))


def ecrits(page):
    """Textes d'une page : {texte sans espaces : hauteur de sa ligne, en mm depuis le haut de la feuille}."""
    return {t.replace(' ', ''): y for t, x, y in textes_pdf(page)}


def pied_present(page):
    e = ecrits(page)
    return e.get('+21671000000', 0) > ZONE_PIED[1] and not any(ZONE_PIED[0] < y < ZONE_PIED[1] for y in e.values())


toutes = [(p, i == 0) for pages in (pages_f6, pages_f30) for i, p in enumerate(pages)]
check('feuille A4 : chaque page mesure exactement 210 × 297 mm', all(exacte(p) for p, _ in toutes), [taille_pdf(p) for p, _ in toutes])
check("feuille A4 : chaque page est habillée jusqu'aux bords — fond crème partout, en-tête olive dès le haut de la première page, "
      'pied olive jusqu\'au bas de toutes', all(habillee(p, premiere) for p, premiere in toutes),
      [(bande_pdf(p, OLIVE_PDF, haut_maxi=1), bande_pdf(p, OLIVE_PDF, haut_mini=250)) for p, _ in toutes])
check('feuille A4 : le pied de page figure en bas de chaque page, et rien ne s\'écrit sur sa place',
      all(pied_present(p) for p, _ in toutes), [sorted(ecrits(p).values())[-4:] for p, _ in toutes])
e2 = ecrits(pages_f30[1])
check('longue facture : la page 2 reprend les titres du tableau sous une marge, et la fin du document reste groupée',
      'DÉSIGNATION' in e2 and 12 < min(e2.values()) < 25 and 'NETÀPAYER' in e2 and 'CACHETETSIGNATURE' in e2
      and 'NETÀPAYER' not in ecrits(pages_f30[0]), (min(e2.values()), sorted(e2)[:6]))
pas_normal = ecrits(pages_f30[0])['Ligne2'] - ecrits(pages_f30[0])['Ligne1']
# 13 lignes : trop pour la mise en page normale, mais le document est resserré juste ce qu'il faut pour une seule feuille
f13 = creer('facture', ALPHA, jour(0), [(f'Ligne {i + 1}', 1, 10, 19) for i in range(13)], avec_timbre='on')
lecteur = PdfReader(io.BytesIO(c.get(f'/documents/{f13}/fichier.pdf').data))
e = ecrits(lecteur.pages[0])
pas_serre = e.get('Ligne2', 0) - e.get('Ligne1', 0)
check('13 lignes : une seule feuille A4, lignes resserrées, tout le document au-dessus du pied de page',
      len(lecteur.pages) == 1 and exacte(lecteur.pages[0]) and habillee(lecteur.pages[0], True) and pied_present(lecteur.pages[0])
      and 5.5 < pas_serre <= pas_normal and all(f'Ligne{i + 1}' in e for i in range(13)) and 'CACHETETSIGNATURE' in e,
      (len(lecteur.pages), pas_serre, pas_normal))
print(f'   (hauteur d\'une ligne : {pas_normal:.2f} mm en temps normal, {pas_serre:.2f} mm pour 13 lignes)')
# De longues notes : la fin du document ne tient plus sous le tableau. Elle passe entière à la page suivante, sans titres de tableau.
fnotes = creer('facture', ALPHA, jour(0), [(f'Ligne {i + 1}', 1, 10, 19) for i in range(10)], avec_timbre='on',
               notes='\n'.join(f'Condition particulière numéro {i + 1}' for i in range(25)))
lecteur = PdfReader(io.BytesIO(c.get(f'/documents/{fnotes}/fichier.pdf').data))
e1p, e2p = (ecrits(lecteur.pages[0]), ecrits(lecteur.pages[1])) if len(lecteur.pages) == 2 else ({}, {})
check('fin de document trop haute : elle passe entière à la page 2, sous 10 mm de marge ; les deux pages sont des feuilles A4 habillées',
      len(lecteur.pages) == 2 and all(exacte(p) and pied_present(p) for p in lecteur.pages)
      and habillee(lecteur.pages[0], True) and habillee(lecteur.pages[1], False)
      and 'Ligne10' in e1p and 'NETÀPAYER' not in e1p and 'DÉSIGNATION' not in e2p
      and all(k in e2p for k in ('NETÀPAYER', 'CACHETETSIGNATURE', 'Conditionparticulièrenuméro25')) and 11 < min(e2p.values()) < 17,
      (len(lecteur.pages), e2p and min(e2p.values()), sorted(e2p)[:5]))
# Le fichier PDF n'exécute qu'un script : celui qui resserre le document. Son empreinte figure dans la règle de sécurité de la page.
import base64, hashlib  # noqa: E402,E401
import vues_documents  # noqa: E402
fscript = creer('facture', ALPHA, jour(0), [('Câble </script><script>document.title = "pirate"</script>', 1, 10, 19)])
page_pdf = contexte(lambda: vues_documents.render_template('document_pdf.html', pour_pdf=True, logo_src='',
                                                           **vues_documents._impression(vues_documents.load_doc(fscript))))
scripts = re.findall(r'<script[^>]*>(.*?)</script>', page_pdf, re.S)
regle = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]*)">', page_pdf)
check('fichier PDF : un seul script, celui de la mise en page, admis par son empreinte ; une désignation ne peut pas en ajouter',
      len(scripts) == 1 and '--serre' in scripts[0] and regle is not None
      and regle.group(1) == "script-src 'sha256-%s'; object-src 'none'" % base64.b64encode(hashlib.sha256(scripts[0].encode()).digest()).decode()
      and '&lt;/script&gt;&lt;script&gt;document.title' in page_pdf and '794px 1123px' in page_pdf,
      (len(scripts), regle and regle.group(1)))
page_ecran = c.get(f'/documents/{fscript}/pdf').text
check("page d'impression à l'écran : même script, feuille déclarée au format A4, sans règle de sécurité propre",
      re.findall(r'<script[^>]*>(.*?)</script>', page_ecran, re.S) == scripts and '@page { size: A4; margin: 0; }' in page_ecran
      and 'Content-Security-Policy' not in page_ecran and 'class="note-pages no-print"' in page_ecran)
for x in (f6, f30, f13, fnotes, fscript):
    post(c, f'/documents/{x}/annuler', {'annuler': '1'})          # hors du périmètre des relances testées plus bas
r = post(c, f'/documents/{bcf}/envoyer', {'a': 'beta@exemple.tn'})
env, msg = boite.dernier()
check('bon de commande envoyé au fournisseur', env.rcpt_tos == ['beta@exemple.tn'] and 'Bon de commande fournisseur' in msg['Subject']
      and list(msg.iter_attachments())[0].get_filename() == f'Bon-de-commande-fournisseur-BCF-{AN}-0001.pdf', (msg['Subject'], [x.get_filename() for x in msg.iter_attachments()]))
# Serveur d'envoi en panne
b.sql("UPDATE societe SET smtp_port = 1")
r = post(c, f'/documents/{e1}/envoyer', {'a': 'gamma@exemple.tn'})
check('serveur injoignable : échec expliqué et noté', 'non envoyé' in message(c, r) and b.one("SELECT COUNT(*) n FROM envois WHERE document_id=%s AND NOT ok", (e1,))['n'] == 1)
b.sql("UPDATE societe SET smtp_port = %s", (PORT,))
b.sql("DELETE FROM envois")

# Relances automatiques : E1 (100 j de retard) et E2 (10 j) ; E3 non échue ; F2… soldées
post(c, f'/documents/{fc}/annuler', {'annuler': '1'})     # la facture de la chaîne sort du périmètre
r = post(c, '/relances/executer')
check('relances désactivées : rien ne part', 'désactivées' in message(c, r) and b.one("SELECT COUNT(*) n FROM envois")['n'] == 0)
check('relances réservées à un administrateur', post(usr, '/relances/executer').status_code == 302 and 'réservée aux administrateurs' in usr.get('/').text)
post(c, '/parametres/email', dict(REGLAGES, smtp_password='', relance_active='on'))
# Hors périmètre : client sans adresse, client qui refuse les relances, facture dont seule la retenue reste due
sm = creer('facture', SANS, jour(-60), [('Sans mail', 1, 100, 19)])
b.sql("UPDATE tiers SET sans_relance = TRUE WHERE id=%s", (MIN,))
refus = creer('facture', MIN, jour(-60), [('Refus de relance', 1, 100, 19)])
ret_seule = creer('facture', ALPHA, jour(-60), [('Retenue seule', 1, 1000, 19)], rs_taux='1.5')
regler(ret_seule, 1172.15, 'virement', jour(-2), retenue=False)        # 1190 − 17,85 : seule la retenue reste due
n_avant = len(boite.recus)
r = post(c, '/relances/executer')
t = message(c, r)
recues = boite.recus[n_avant:]
check('1re passe : 2 relances (E1 et E2)', '2 relance(s) envoyée(s)' in t and len(recues) == 2, t[t.find('Relances'):t.find('Relances') + 160])
dest = sorted(tuple(sorted(e.rcpt_tos)) for e in recues)
check('relances adressées au client, copie à la société', dest == [('archive@exemple.tn', 'gamma@exemple.tn')] * 2, dest)
msg = email.message_from_bytes(recues[0].content, policy=email.policy.default)
corps = msg.get_body().get_content()
check('relance : objet, montant restant, facture jointe', 'Rappel : facture n°' in msg['Subject'] and b.doc(e1)['numero'] in msg['Subject'] and '1 191.000 TND' in corps
      and 'arrivée à échéance' in corps and len(list(msg.iter_attachments())) == 1, (msg['Subject'], corps[:200]))
check('relances notées', b.one("SELECT COUNT(*) n FROM envois WHERE genre='relance' AND ok")['n'] == 2 and b.one("SELECT COUNT(*) n FROM journal WHERE action='Relances'")['n'] >= 1)
n_avant = len(boite.recus)
bilan = contexte(vues_courriel.executer_relances)
check("2e passe le même jour : rien (intervalle de 15 jours)", (bilan['envoyees'], bilan['ignorees']) == (0, 2) and len(boite.recus) == n_avant, bilan)
bilan = contexte(vues_courriel.executer_relances, J + timedelta(days=14))
check('14 jours après : toujours rien', bilan['envoyees'] == 0, bilan)
bilan = contexte(vues_courriel.executer_relances, J + timedelta(days=16))
check('16 jours après : 2e relance pour E1 et E2', bilan['envoyees'] == 2 and len(boite.recus) == n_avant + 2, bilan)
# 40 jours après : E1 et E2 ont atteint le maximum (2) ; E3 est échue depuis 10 jours → 1re relance
bilan = contexte(vues_courriel.executer_relances, J + timedelta(days=40))
env, msg = boite.dernier()
check('40 jours après : maximum atteint pour E1 et E2, 1re relance de E3', (bilan['envoyees'], bilan['ignorees']) == (1, 2) and b.doc(e3)['numero'] in msg['Subject'], (bilan, msg['Subject']))
check('jamais relancés : sans adresse, refus du client, retenue seule', b.one("SELECT COUNT(*) n FROM envois WHERE document_id IN (%s, %s, %s)", (sm, refus, ret_seule))['n'] == 0)
# Une facture payée entre-temps n'est plus relancée
b.sql("DELETE FROM envois")
regler(e1, 1191, 'virement')
bilan = contexte(vues_courriel.executer_relances)
check('facture payée : plus de relance', bilan['envoyees'] == 1 and b.one("SELECT COUNT(*) n FROM envois WHERE document_id=%s", (e1,))['n'] == 0, bilan)
r = post(c, f'/documents/{e1}/relancer')
check('relance manuelle refusée sur une facture soldée', 'non soldée' in message(c, r))
n_avant = len(boite.recus)
r = post(c, f'/documents/{e3}/relancer')
check('relance manuelle immédiate', 'Relance de la facture' in message(c, r) and len(boite.recus) == n_avant + 1)
# Le service automatique (relances.py) s'exécute dans un processus à part
b.sql("DELETE FROM envois")
n_avant = len(boite.recus)
p = subprocess.run([sys.executable, os.path.join(RACINE, 'relances.py')], cwd=RACINE, capture_output=True, text=True, encoding='utf-8',
                   env=dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUTF8='1'), timeout=180)
check('service de relances (relances.py) : une passe complète', p.returncode == 0 and 'relance(s) envoyée(s)' in p.stdout and len(boite.recus) > n_avant, (p.returncode, p.stdout[-200:], p.stderr[-300:]))
check('relances du service notées « automate »', b.one("SELECT COUNT(*) n FROM envois WHERE envoye_par='automate' AND ok")['n'] == len(boite.recus) - n_avant)
# Panne du serveur pendant une passe : arrêt après 3 échecs, sans plantage
b.sql("DELETE FROM envois")
for i in range(4):
    creer('facture', GAMMA, jour(-80), [(f'Impayée {i}', 1, 10, 19)])
b.sql("UPDATE societe SET smtp_port = 1")
bilan = contexte(vues_courriel.executer_relances)
check('serveur en panne : arrêt après 3 échecs consécutifs', bilan['erreurs'] == 3 and bilan['envoyees'] == 0 and 'Arrêt' in bilan['message'], bilan)
b.sql("UPDATE societe SET smtp_port = %s", (PORT,))
# Depuis l'écran, les relances partent par lots : ici 1 sur les 5 à faire (4 impayées + E2)
bilan = contexte(vues_courriel.executer_relances, None, 1)
check('relances par lots : 1 envoyée, 4 restantes annoncées', (bilan['envoyees'], bilan['restantes']) == (1, 4) and 'Il en reste 4' in bilan['message'], bilan)
check('chaque relance est enregistrée aussitôt', b.one("SELECT COUNT(*) n FROM envois WHERE genre='relance' AND ok")['n'] == 1)
bilan = contexte(vues_courriel.executer_relances)
check('la passe suivante termine sans doublon', (bilan['envoyees'], bilan['ignorees']) == (4, 1), bilan)
smtp.stop()

# ═══ 7. RETENUE CHOISIE APRÈS LE RÈGLEMENT : « Constater la retenue » ═══
# Cas rencontré : facture payée comptant (1300 HT → 1547 TTC + timbre 1 = 1548), puis taux de 0,5 % choisi en la
# modifiant. Retenue 0,5 % × 1547 = 7,735 ; mais la facture était déjà soldée, donc aucune retenue enregistrée :
# l'état des retenues restait vide, et plus aucun règlement n'était possible pour l'y faire entrer.
DATE_R = jour(-2)                               # « lire » (message affiché, entités HTML décodées) est défini plus haut
r7 = creer('facture', SANS, DATE_R, [('test', 1, 1300, 19)], avec_timbre='on', paiement_comptant='especes')
check('R7 : payée comptant sans retenue', lignes_reglement(r7) == [('especes', 1548.0)] and b.doc(r7)['statut'] == 'paye', lignes_reglement(r7))
check("R7 : sans retenue prévue, rien n'est signalé", 'Retenue à la source non constatée' not in c.get(f'/documents/{r7}').text)
valeurs = {'type': 'facture', 'client_id': SANS, 'exercice': AN, 'date_doc': DATE_R, 'avec_timbre': 'on', 'rs_taux': '0.5',
           'desc_0': 'test', 'qte_0': '1', 'pu_0': '1300', 'tva_0': '19'}
t = lire(post(c, f'/documents/{r7}/edit', valeurs))
d = b.doc(r7)
check('R7 modifiée : retenue prévue 7.735, document toujours soldé, avertissement donné',
      m3(d['rs_attendue']) == 7.735 and d['statut'] == 'paye' and 'La retenue prévue (7.735 TND) n' in t and 'Constater la retenue' in t, t[:400])
check('R7 : absente de l\'état (rien de constaté), mais montrée à part, « soldé sans la retenue »',
      contexte(vues_reglements.retenues_periode, DATE_R, DATE_R)['subies'] == []
      and [(x['id'], x['manque'], x['soldee']) for x in contexte(vues_reglements.retenues_a_constater, DATE_R, DATE_R)] == [(r7, 7.735, True)])
t = c.get(f'/retenues?du={DATE_R}&au={DATE_R}').text
check("page des retenues : section « prévues, pas encore constatées » avec le document", 'Retenues prévues, pas encore constatées' in t
      and d['numero'] in t and 'Soldé sans la retenue' in t)
t = c.get(f'/documents/{r7}').text
check('fiche : retenue non constatée signalée, avec le bouton', 'Retenue à la source non constatée : 7.735 TND' in t
      and f'action="/documents/{r7}/constater-retenue"' in t)
t = lire(post(c, f'/documents/{r7}/constater-retenue'))
d = b.doc(r7)
check('« Constater la retenue » : espèces 1540.265 + retenue 7.735 au même jour, total inchangé, document soldé',
      lignes_reglement(r7) == [('especes', 1540.265), ('retenue', 7.735)] and d['statut'] == 'paye' and abs(d['reste']) < 0.001
      and b.rows("SELECT DISTINCT date_reglement::text j FROM reglements WHERE document_id=%s", (r7,)) == [{'j': DATE_R}]
      and 'Retenue constatée' in t and '1 548.000 à 1 540.265' in t, (lignes_reglement(r7), t[:300]))
res = contexte(vues_reglements.retenues_periode, DATE_R, DATE_R)
check("R7 : la retenue entre dans l'état, à la date du règlement, et n'est plus « à constater »",
      [(x['doc_id'], x['montant'], x['mode']) for x in res['subies']] == [(r7, 7.735, 'retenue')]
      and contexte(vues_reglements.retenues_a_constater, DATE_R, DATE_R) == []
      and 'Retenue à la source non constatée' not in c.get(f'/documents/{r7}').text, res['subies'])
check('« Constater la retenue » une 2e fois : rien à faire', 'Aucune retenue à constater' in lire(post(c, f'/documents/{r7}/constater-retenue'))
      and len(lignes_reglement(r7)) == 2)
# Achat soldé puis taux choisi : c'est nous qui retenons → la retenue reçoit son n° de certificat
a7 = creer('achat', BETA, DATE_R, [('Câbles', 1, 1000, 19)], numero='FB-777', paiement_comptant='virement')
post(c, f'/documents/{a7}/edit', {'type': 'achat', 'client_id': BETA, 'exercice': AN, 'date_doc': DATE_R, 'numero': 'FB-777', 'rs_taux': '1',
                                  'desc_0': 'Câbles', 'qte_0': '1', 'pu_0': '1000', 'tva_0': '19'})
post(c, f'/documents/{a7}/constater-retenue')
ret = b.one("SELECT montant, reference FROM reglements WHERE document_id=%s AND mode='retenue'", (a7,))
check('achat : retenue opérée constatée (11.900) avec son n° de certificat', ret is not None and m3(ret['montant']) == 11.9
      and ret['reference'].startswith('RS-') and lignes_reglement(a7)[0] == ('virement', 1178.1), (ret, lignes_reglement(a7)))
# Facture réglée par petits montants, tous plus petits que la retenue : on ne bricole rien, on explique
p7 = creer('facture', SANS, DATE_R, [('Petits règlements', 1, 10, 0)])
regler(p7, 4, 'especes', DATE_R)
regler(p7, 6, 'especes', DATE_R)
b.sql("UPDATE documents SET rs_taux = 70 WHERE id=%s", (p7,))      # retenue 7 : plus grande que chaque règlement (4 et 6)
t = lire(post(c, f'/documents/{p7}/constater-retenue'))
check('aucun règlement assez grand : refus expliqué, rien de modifié', 'Aucun règlement assez grand' in t
      and lignes_reglement(p7) == [('especes', 4.0), ('especes', 6.0)], (t[:200], lignes_reglement(p7)))
lec7 = b.client('lina', 'Lecture-Code-11')
post(lec7, f'/documents/{r7}/constater-retenue')
check('lecture seule : « Constater la retenue » refusé', len(lignes_reglement(r7)) == 2)


# ═══ 8. SUPPRIMER UN DOCUMENT RÉGLÉ, AVEC SES RÈGLEMENTS ═══
# 100 HT + TVA 19 + timbre 1 = 120 ; retenue 1,5 % × 119 = 1,785 → espèces 118,215 + retenue 1,785
s8 = creer('facture', SANS, jour(-1), [('À supprimer', 1, 100, 19)], avec_timbre='on', rs_taux='1.5', paiement_comptant='especes')
numero8 = b.doc(s8)['numero']
check('S8 : payée comptant, retenue comprise (2 règlements)', lignes_reglement(s8) == [('especes', 118.215), ('retenue', 1.785)], lignes_reglement(s8))
t = lire(post(c, f'/documents/{s8}/delete', {'avec_reglements': '1'}))
check('corbeille confirmée : le document part avec ses règlements', b.one("SELECT COUNT(*) n FROM documents WHERE id=%s", (s8,))['n'] == 0
      and b.one("SELECT COUNT(*) n FROM reglements WHERE document_id=%s", (s8,))['n'] == 0
      and f'Facture {numero8} supprimé avec 2 règlements (120.000 TND).' in t, t[t.find('Facture'):][:200])
check('la suppression et ses règlements sont notés dans le journal de sécurité',
      b.one("SELECT COUNT(*) n FROM journal WHERE detail LIKE %s", (f'%{numero8} supprimé avec 2 règlements (120.000 TND)%',))['n'] == 1)
v8 = creer('facture', SANS, jour(-1), [('Verrouillée', 1, 100, 19)], paiement_comptant='virement')
post(c, f'/documents/{v8}/verrouiller', {'verrouille': '1'})
t = lire(post(c, f'/documents/{v8}/delete', {'avec_reglements': '1'}))
check('document verrouillé : jamais supprimé, même avec ses règlements', b.doc(v8) is not None and len(lignes_reglement(v8)) == 1 and 'verrouillé' in t)
post(c, f'/documents/{v8}/verrouiller', {'verrouille': '0'})
post(lec7, f'/documents/{v8}/delete', {'avec_reglements': '1'})
check('lecture seule : suppression refusée', b.doc(v8) is not None and len(lignes_reglement(v8)) == 1)


# ═══ 9. VERROUILLAGE : TOUT LE MONDE VERROUILLE, SEUL UN ADMINISTRATEUR DÉVERROUILLE ═══
def journalise(action, qui, texte):
    return b.one("SELECT COUNT(*) n FROM journal WHERE action=%s AND username=%s AND detail LIKE %s", (action, qui, f'%{texte}%'))['n']


usr9 = b.client('sami', 'Saisie-Code-22')                # compte « utilisateur » (non administrateur)
v9 = creer('facture', SANS, jour(-1), [('À valider', 1, 100, 19)])
numero9 = b.doc(v9)['numero']
t = html.unescape(message(usr9, post(usr9, f'/documents/{v9}/verrouiller', {'verrouille': '1'})))
check('utilisateur : verrouille une facture', b.doc(v9)['verrouille'] and f'{numero9} verrouillé — plus de modification possible.' in t, t[:300])
check("utilisateur : la fiche verrouillée ne propose ni « Déverrouiller », ni « Modifier », ni la corbeille",
      'Verrouillé</span>' in t and 'Seul un administrateur peut le déverrouiller' in t and 'name="verrouille" value="0"' not in t
      and 'Déverrouiller</button>' not in t and f'/documents/{v9}/edit"' not in t and f'/documents/{v9}/delete"' not in t)
t = html.unescape(message(usr9, post(usr9, f'/documents/{v9}/verrouiller', {'verrouille': '0'})))
attendu = f'Seul un administrateur peut déverrouiller {numero9}. Pour corriger une facture déjà remise au client, faites un avoir.'
check('utilisateur : « Déverrouiller » envoyé quand même → refusé, expliqué, la facture reste verrouillée',
      b.doc(v9)['verrouille'] and attendu in t, t[t.find('Seul'):][:300])
check('la tentative est notée « Refus » dans le journal de sécurité, au nom du compte', journalise('Refus', 'sami', attendu) == 1)
post(usr9, f'/documents/{v9}/edit', {'type': 'facture', 'client_id': SANS, 'exercice': AN, 'date_doc': jour(-1),
                                     'desc_0': 'À valider', 'qte_0': '1', 'pu_0': '999', 'tva_0': '19'})
check('utilisateur : la facture verrouillée reste non modifiable', m3(b.doc(v9)['total_ht']) == 100)
t = c.get(f'/documents/{v9}').text
trouve = re.search(r"onclick='return confirm\((\".*?\")\)'", t)
confirmation = json.loads(trouve.group(1)) if trouve else ''
check('administrateur : « Déverrouiller » proposé, avec une confirmation qui dit ce que cela rouvre',
      'name="verrouille" value="0"' in t and 'Seul un administrateur peut le déverrouiller' not in t
      and confirmation == f"Déverrouiller la facture {numero9} ?\n\nElle pourra de nouveau être modifiée et supprimée. "
                          "Pour corriger une facture déjà remise au client, préférez un avoir.", confirmation)
t = lire(post(c, f'/documents/{v9}/verrouiller', {'verrouille': '0'}))
check('administrateur : facture déverrouillée, de nouveau modifiable', not b.doc(v9)['verrouille']
      and f'{numero9} déverrouillé : il peut de nouveau être modifié et supprimé.' in t and f'/documents/{v9}/edit"' in t, t[:300])
check("le déverrouillage est noté « Modification » dans le journal, au nom de l'administrateur",
      journalise('Modification', 'admin', f'{numero9} déverrouillé') == 1)
post(c, f'/documents/{v9}/verrouiller', {'verrouille': '0'})
check('« Déverrouiller » renvoyé (double clic) : rien ne change, rien de plus au journal',
      not b.doc(v9)['verrouille'] and journalise('Modification', 'admin', f'{numero9} déverrouillé') == 1)
post(lec7, f'/documents/{v9}/verrouiller', {'verrouille': '1'})
check('lecture seule : ne verrouille pas', not b.doc(v9)['verrouille'])
t = c.get('/utilisateurs').text
check('page des utilisateurs : le rôle administrateur annonce le déverrouillage des factures',
      'y compris paramètres, utilisateurs et déverrouillage des factures' in html.unescape(t))


# ═══ 10. SIGNATURE DES E-MAILS, AVEC LE LOGO DE LA SOCIÉTÉ ═══
import logo  # noqa: E402
from outils import png_essai  # noqa: E402

with socket.socket() as s:
    s.bind(('127.0.0.1', 0))
    PORT10 = s.getsockname()[1]
boite10 = Boite()
smtp10 = Controller(boite10, hostname='127.0.0.1', port=PORT10)
smtp10.start()
R10 = dict(REGLAGES, smtp_port=str(PORT10), smtp_password='')
post(c, '/parametres/email', R10)
SIGNATURE = 'Prénom Nom\nService facturation\n{societe}'
FONCE = (20, 30, 40, 255)


def logo_essai(point, largeur=60, hauteur=30):
    """Logo à fond transparent, avec des marges : un cadre (comme les lettres d'un logo, vide au milieu) de 30 × 10."""
    lignes = []
    for y in range(hauteur):
        ligne = bytearray(bytes(4) * largeur)
        if y in (10, 11, 18, 19):
            ligne[15 * 4:45 * 4] = bytes(point) * 30
        elif 10 < y < 19:
            ligne[15 * 4:17 * 4] = bytes(point) * 2
            ligne[43 * 4:45 * 4] = bytes(point) * 2
        lignes.append(bytes(ligne))
    return png_essai(largeur, hauteur, 6, 8, lignes)


def dernier10():
    m = email.message_from_bytes(boite10.recus[-1].content, policy=email.policy.default)
    texte = m.get_body(('plain',)).get_content().replace('\r\n', '\n')
    page = m.get_body(('html',))
    images = [p for p in m.walk() if p.get_content_type() == 'image/png']
    return m, texte, page.get_content() if page else None, images


def logo_dans_page(page, images):
    """Le logo est joint au message et appelé dans la version HTML par son « cid »."""
    return len(images) == 1 and page is not None and f"cid:{images[0]['Content-ID'].strip('<>')}" in page


# Logo foncé importé tel quel : le serveur le prépare pour les documents (passé en clair) et garde l'original
r = post(c, '/upload-logo', {'logo_file': (io.BytesIO(logo_essai(FONCE)), 'logo.png')}, content_type='multipart/form-data')
soc = b.one("SELECT logo_url FROM societe")
check('logo importé et préparé pour les documents (passé en clair)', r.json.get('ok') and soc['logo_url'].endswith('p'), soc)
t = c.get('/parametres').text
check('Paramètres : partie « Signature des e-mails » — zone de saisie mise en forme (jointe au formulaire par la page), place du logo, aperçu',
      'Signature des e-mails' in t and 'id="signature" class="zone-signature" contenteditable="true"' in t
      and 'name="email_signature_html" id="signatureHtml" disabled' in t and 'name="email_signature_position"' in t
      and '<option value="sans" selected>' in t and 'id="apercuSignature"></div>' in t and 'Aucun logo' not in t,
      t[t.find('id="signaturePosition"'):][:400])
r = c.get('/logo/logo-courriel.png')
lu = logo.lire_png(r.data) if r.status_code == 200 else (0, 0, b'')
vus = {bytes(lu[2][i:i + 4]) for i in range(0, len(lu[2]), 4)}
check("logo des e-mails : tiré de l'original (couleurs foncées, pas la version claire des documents), recadré, sur du blanc",
      r.mimetype == 'image/png' and lu[:2] == (30, 10) and vus == {bytes(FONCE), bytes((255, 255, 255, 255))}, (r.status_code, lu[:2], vus))

# Signature en texte simple, logo dessous
VERSION_LOGO = soc['logo_url'].partition('?')[2]
post(c, '/parametres/email', dict(R10, email_signature=SIGNATURE, email_signature_position='dessous'))
soc = b.one("SELECT email_signature, email_signature_html, email_signature_logo, email_signature_position FROM societe")
check('signature en texte simple et logo dessous enregistrés',
      tuple(soc.values()) == (SIGNATURE, '', True, 'dessous'), soc)
t = c.get('/parametres').text
check("Paramètres : la signature revient dans la zone de saisie ; l'aperçu est le bloc des e-mails — signature, {societe} remplacé, puis logo",
      '>Prénom Nom<br>Service facturation<br>{societe}</div>' in t and '<option value="dessous" selected>' in t
      and ('>Prénom Nom<br>Service facturation<br>D-Technology</div><div style="margin-top:12px">'
           f'<img src="/logo/logo-courriel.png?{VERSION_LOGO}" width="30" height="10" alt="D-Technology"') in t,
      t[t.find('id="apercuSignature"'):][:500])
s10 = creer('facture', GAMMA, jour(-40), [('Signature', 1, 100, 19)])
t = html.unescape(c.get(f'/documents/{s10}').text)
check("« Envoyer » : la fenêtre dit que la signature et le logo seront ajoutés ; le message proposé s'arrête à « Cordialement, »",
      'Votre signature et le logo sont ajoutés à la fin.' in t and 'Cordialement,</textarea>' in t, t[t.find('Cordialement'):][:80])
n_avant = len(boite10.recus)
r = post(c, f'/documents/{s10}/envoyer', {'a': 'gamma@exemple.tn'})
m, texte, page, images = dernier10()
check('facture envoyée : signature sous le message, {societe} remplacé, sans répéter le nom de la société',
      len(boite10.recus) == n_avant + 1 and texte.endswith('Cordialement,\n\nPrénom Nom\nService facturation\nD-Technology\n')
      and texte.count('D-Technology') == 1, texte[-160:])
check('facture envoyée : version HTML avec la signature et le logo des e-mails, PDF toujours joint',
      logo_dans_page(page, images) and images[0].get_content() == c.get('/logo/logo-courriel.png').data
      and 'Service facturation<br>' in page and [p.get_filename() for p in m.iter_attachments()] == [f"Facture-{b.doc(s10)['numero']}.pdf"],
      (page or '')[:400])
r = post(c, f'/documents/{s10}/relancer')
m, texte, page, images = dernier10()
check('relance : même signature, même logo', 'Relance de la facture' in lire(r) and 'Rappel' in m['Subject']
      and texte.endswith('Prénom Nom\nService facturation\nD-Technology\n') and logo_dans_page(page, images), texte[-120:])
r = post(c, '/parametres/email', dict(R10, email_signature=SIGNATURE, email_signature_position='dessous', essai='1', essai_a='moi@exemple.tn'))
m, texte, page, images = dernier10()
check("message d'essai : avec la signature et le logo, pour voir le résultat", 'Essai' in m['Subject']
      and texte.endswith('Prénom Nom\nService facturation\nD-Technology\n') and logo_dans_page(page, images), texte)
post(c, '/parametres/email', R10)
soc = b.one("SELECT email_signature, email_signature_html, email_signature_logo, email_signature_position FROM societe")
check('formulaire arrivé sans la signature ni la place du logo (script de la page en panne) : celles en place sont gardées',
      tuple(soc.values()) == (SIGNATURE, '', True, 'dessous'), soc)

# Pas de logo : texte seul ; signature avec des caractères spéciaux : échappée dans la version HTML
post(c, '/parametres/email', dict(R10, email_signature=SIGNATURE, email_signature_position='sans'))
t = html.unescape(c.get(f'/documents/{s10}').text)
post(c, f'/documents/{s10}/envoyer', {'a': 'gamma@exemple.tn'})
m, texte, page, images = dernier10()
soc = b.one("SELECT email_signature_logo, email_signature_position FROM societe")
check('« Pas de logo » : signature seule, e-mail en texte simple ; la place choisie avant est gardée pour plus tard',
      'Votre signature est ajoutée à la fin.' in t and page is None and not images
      and texte.endswith('Service facturation\nD-Technology\n') and tuple(soc.values()) == (False, 'dessous')
      and '<option value="sans" selected>' in c.get('/parametres').text, (texte[-100:], soc))
post(c, '/parametres/email', dict(R10, email_signature='<b>Gras</b> & <script>x</script>', email_signature_position='dessous'))
post(c, f'/documents/{s10}/envoyer', {'a': 'gamma@exemple.tn'})
m, texte, page, images = dernier10()
check('signature avec des balises, envoyée comme du texte : affichée telle quelle, jamais interprétée', page is not None and '&lt;b&gt;Gras&lt;/b&gt; &amp; &lt;script&gt;' in page
      and '<script>' not in page and texte.endswith('<b>Gras</b> & <script>x</script>\n'), (page or '')[-500:])
post(c, '/parametres/email', dict(R10, email_signature='', email_signature_position='dessous'))
t = html.unescape(c.get(f'/documents/{s10}').text)
post(c, f'/documents/{s10}/envoyer', {'a': 'gamma@exemple.tn'})
m, texte, page, images = dernier10()
check('logo seul, sans signature : le logo sous le message, la ligne du nom de la société gardée',
      'Le logo est ajouté à la fin.' in t and 'Cordialement,\nD-Technology</textarea>' in t and logo_dans_page(page, images)
      and texte.endswith('Cordialement,\nD-Technology\n'), texte[-80:])

# Signature collée avec sa mise en forme (ici, ce qu'Outlook met dans le presse-papiers), logo à sa gauche
COLLAGE = ('<table border=0><tr><td><p class=MsoNormal><img width=165 height=27 src="file:///C:/Temp/clip_image002.png"></p></td><td>'
           '<p class=MsoNormal><b><i><span style=\'font-size:10.0pt;font-family:"Garamond",serif;color:#1F3864\'>Prénom Nom<o:p></o:p></span></i></b></p>'
           '<p class=MsoNormal><i><span style=\'font-size:9.0pt;font-family:"Garamond",serif;color:#1F3864\'>Sales Manager<o:p></o:p></span></i></p>'
           '<p class=MsoNormal><i>Mobile: +216 00 000 000 – Email: </i><a href="mailto:commercial@exemple.tn">commercial@exemple.tn</a> – {societe}</p>'
           '</td></tr></table><p class=MsoNormal><o:p>&nbsp;</o:p></p><script>alert(1)</script>')
GARAMOND = "Garamond,Georgia,'Times New Roman',serif"
PROPRE = (f'<span style="color:#1f3864;font-family:{GARAMOND};font-size:13px"><b><i>Prénom Nom</i></b></span><br>'
          f'<span style="color:#1f3864;font-family:{GARAMOND};font-size:12px"><i>Sales Manager</i></span><br>'
          '<i>Mobile: +216 00 000 000 – Email: </i>commercial@exemple.tn – {societe}')
TEXTE_PROPRE = 'Prénom Nom\nSales Manager\nMobile: +216 00 000 000 – Email: commercial@exemple.tn – {societe}'
r = post(c, '/parametres/signature', {'html': COLLAGE, 'position': 'gauche'})
apercu = (r.json or {}).get('apercu', '')
check("collage dans la zone de saisie : le serveur rend la signature mise au propre (logo du collage signalé) et l'aperçu — logo de la "
      "société à gauche, adresse liée, {societe} remplacé ; rien n'est enregistré",
      r.json.get('html') == PROPRE and r.json.get('images') is True and apercu.startswith('<table role="presentation"')
      and f'<img src="/logo/logo-courriel.png?{VERSION_LOGO}" width="30" height="10" alt="D-Technology"' in apercu
      and apercu.endswith('<i>Mobile: +216 00 000 000 – Email: </i><a href="mailto:commercial@exemple.tn">commercial@exemple.tn</a> – D-Technology</td></tr></table>')
      and b.one("SELECT email_signature s FROM societe")['s'] == '', r.json)
r = post(c, '/parametres/signature', {'html': '<b>Seule</b>', 'position': 'sans'})
check("aperçu sans logo : la signature seule ; signature vide et pas de logo : aperçu vide",
      r.json == {'html': '<b>Seule</b>', 'images': False, 'apercu': '<div style="font-size:14px;line-height:1.4;color:#3A4030"><b>Seule</b></div>'}
      and post(c, '/parametres/signature', {'html': ' <br> ', 'position': 'sans'}).json == {'html': '', 'images': False, 'apercu': ''}, r.json)
post(c, '/parametres/email', dict(R10, email_signature_html=COLLAGE, email_signature_position='gauche'))
soc = b.one("SELECT email_signature, email_signature_html, email_signature_logo, email_signature_position FROM societe")
check('signature mise en forme enregistrée : réécrite par le serveur (jamais gardée telle que reçue), son texte à côté, logo à gauche',
      tuple(soc.values()) == (TEXTE_PROPRE, PROPRE, True, 'gauche'), soc)
t = c.get('/parametres').text
check("Paramètres : la zone de saisie reprend la signature mise en forme, « À gauche de la signature » est choisi, l'aperçu est le tableau des e-mails",
      f'>{PROPRE}</div>' in t and '<option value="gauche" selected>' in t and 'id="apercuSignature"><table role="presentation"' in t
      and 'alert(1)' not in t and 'clip_image' not in t, t[t.find('id="signature"'):][:600])
t = html.unescape(c.get(f'/documents/{s10}').text)
post(c, f'/documents/{s10}/envoyer', {'a': 'gamma@exemple.tn'})
m, texte, page, images = dernier10()
check('facture envoyée avec la signature mise en forme : le logo à gauche, puis le nom en gras italique, la fonction et les coordonnées',
      'Votre signature et le logo sont ajoutés à la fin.' in t and 'Cordialement,</textarea>' in t and logo_dans_page(page, images)
      and '<td valign="middle" style="padding:0 14px 0 0;vertical-align:middle"><img src="cid:' in page
      and f'<span style="color:#1f3864;font-family:{GARAMOND};font-size:13px"><b><i>Prénom Nom</i></b></span><br>' in page
      and '<a href="mailto:commercial@exemple.tn">commercial@exemple.tn</a> – D-Technology</td></tr></table>' in page
      and page.index('<img ') < page.index('Prénom Nom') and 'alert(1)' not in page
      and [p.get_filename() for p in m.iter_attachments()] == [f"Facture-{b.doc(s10)['numero']}.pdf"], (page or '')[-900:])
check('… et son texte seul, ligne par ligne, pour les messageries sans HTML',
      texte.endswith('Cordialement,\n\nPrénom Nom\nSales Manager\nMobile: +216 00 000 000 – Email: commercial@exemple.tn – D-Technology\n'), texte[-200:])
post(c, '/parametres/email', dict(R10, email_signature_html=PROPRE, email_signature_position='sans'))
post(c, f'/documents/{s10}/envoyer', {'a': 'gamma@exemple.tn'})
m, texte, page, images = dernier10()
check('signature mise en forme sans logo : e-mail en HTML tout de même (gras, italique), sans image',
      page is not None and not images and '<table' not in page and '<b><i>Prénom Nom</i></b>' in page
      and b.one("SELECT email_signature_html h FROM societe")['h'] == PROPRE, (page or '')[-400:])
# Contenu hostile : envoyé par le formulaire, ou déjà en base (relu à chaque usage, il n'en sort jamais tel quel)
PIEGE = ('<img src=x onerror=alert(1)><b onclick="alert(2)">Gras</b><script>alert(3)</script> <a href="javascript:alert(4)">lien</a>'
         '<span style="color:red;background:url(javascript:alert(5))"> rouge</span><iframe src="//pirate.tn"></iframe>')
post(c, '/parametres/email', dict(R10, email_signature_html=PIEGE, email_signature_position='gauche'))
soc = b.one("SELECT email_signature, email_signature_html FROM societe")
t = c.get('/parametres').text
PIEGES = r'alert\([1-5]\)|onerror=alert|onclick="alert|javascript:alert|pirate\.tn|src=x'
check('signature piégée : seuls le texte et sa mise en forme sont enregistrés et affichés',
      tuple(soc.values()) == ('Gras lien rouge', '<b>Gras</b> lien<span style="color:#ff0000"> rouge</span>')
      and '><b>Gras</b> lien<span style="color:#ff0000"> rouge</span></div>' in t and not re.search(PIEGES, t),
      (soc, re.findall(PIEGES, t)))
b.sql("UPDATE societe SET email_signature_html = %s", (PIEGE + '<p><u>Brut</u></p>',))
t = c.get('/parametres').text
post(c, f'/documents/{s10}/envoyer', {'a': 'gamma@exemple.tn'})
m, texte, page, images = dernier10()
check("signature piégée déjà en base : relue avant d'être affichée ou envoyée",
      '<b>Gras</b> lien<span style="color:#ff0000"> rouge</span><br><u>Brut</u></div>' in t
      and '<b>Gras</b> lien<span style="color:#ff0000"> rouge</span><br><u>Brut</u></td></tr></table>' in page
      and not re.search(PIEGES, t + page) and texte.endswith('Gras lien rouge\nBrut\n'),
      (re.findall(PIEGES, t + (page or '')), (page or '')[-400:]))
check('signature en cours de saisie : lecture réservée aux administrateurs, rien de changé par un autre compte',
      post(usr, '/parametres/signature', {'html': '<b>x</b>', 'position': 'gauche'}).status_code == 302
      and post(usr, '/parametres/email', dict(R10, email_signature_html='<b>Pirate</b>', email_signature_position='sans')).status_code == 302
      and b.one("SELECT email_signature_logo l FROM societe")['l'] is True)
post(c, '/parametres/email', dict(R10, email_signature=SIGNATURE, email_signature_position='dessous'))
soc = b.one("SELECT email_signature, email_signature_html, email_signature_logo, email_signature_position FROM societe")
check('retour à une signature en texte simple : la version mise en forme est effacée', tuple(soc.values()) == (SIGNATURE, '', True, 'dessous'), soc)

# Logo réimporté depuis la page (préparé dans le navigateur, avec sa version pour les e-mails)
pour_courriel = logo.pour_courriel(logo_essai((200, 30, 30, 255)))[0]
r = post(c, '/upload-logo', {'logo_file': (io.BytesIO(logo.preparer(logo_essai(FONCE))['png']), 'logo.png'), 'prepare': '1',
                             'logo_courriel': (io.BytesIO(pour_courriel), 'logo-courriel.png')}, content_type='multipart/form-data')
dossier = os.path.join(os.environ['LOGO_DIR'], 'test')
check("logo préparé dans le navigateur : sa version pour les e-mails est gardée telle quelle, l'ancien original oublié",
      r.json.get('ok') and c.get('/logo/logo-courriel.png').data == pour_courriel and not os.path.exists(os.path.join(dossier, 'logo-origine.png')))
post(c, f'/documents/{s10}/envoyer', {'a': 'gamma@exemple.tn'})
m, texte, page, images = dernier10()
check("l'e-mail suivant porte le nouveau logo", logo_dans_page(page, images) and images[0].get_content() == pour_courriel)
r = post(c, '/upload-logo', {'logo_file': (io.BytesIO(logo.preparer(logo_essai(FONCE))['png']), 'logo.png'), 'prepare': '1',
                             'logo_courriel': (io.BytesIO(png_essai(500, 1, 6, 8, [bytes(2000)])), 'logo-courriel.png')},
         content_type='multipart/form-data')
lu = logo.lire_png(c.get('/logo/logo-courriel.png').data)
vus = {bytes(lu[2][i:i + 4]) for i in range(0, len(lu[2]), 4)}
check("version pour les e-mails trop grande : refusée, le serveur en fabrique une (logo clair repassé en olive)",
      r.json.get('ok') and lu[:2] == (30, 10) and vus == {bytes(logo.OLIVE) + b'\xff', bytes((255, 255, 255, 255))}, (lu[:2], vus))

# Sans logo utilisable : les e-mails partent sans lui, et la page le dit
b.sql("UPDATE societe SET logo_url = ''")
t = html.unescape(c.get('/parametres').text)
post(c, f'/documents/{s10}/envoyer', {'a': 'gamma@exemple.tn'})
m, texte, page, images = dernier10()
check('logo retiré : la page le signale, les e-mails gardent la signature, sans logo',
      "Aucun logo pour l'instant" in t and '/logo/logo-courriel.png' not in t and page is None and texte.endswith('D-Technology\n')
      and c.get('/logo/logo-courriel.png').status_code == 404)
b.sql("UPDATE societe SET logo_url = '/logo/logo.jpg?v=1'")
t = html.unescape(c.get('/parametres').text)
check("logo dans un autre format que PNG : la page invite à le réimporter", 'ne peut pas être repris dans les e-mails' in t
      and 'Votre signature est ajoutée à la fin.' in html.unescape(c.get(f'/documents/{s10}').text))
check('signature : réglage réservé aux administrateurs', post(usr, '/parametres/email', dict(R10, email_signature='Pirate')).status_code == 302
      and b.one("SELECT email_signature s FROM societe")['s'] == SIGNATURE)
smtp10.stop()

b.fin()
