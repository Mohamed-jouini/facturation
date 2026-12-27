"""Documents : devis, bons de commande et de livraison, factures, avoirs, achats.

Calculs (totaux, retenue à la source, reste dû), saisie, chaîne des documents,
impression, PDF et pièces jointes.
"""
import base64
import hashlib
import io
import os
import re
from calendar import monthrange
from datetime import date

from flask import abort, flash, g, jsonify, render_template, request, send_file

import courriel
import fichiers
import pdf
from app import (APP_NAME, DOC_TYPES, ETATS, MODES_REGLEMENT,
                 MODES_RETENUE, NUM_FORMATS, RE_LOGO, TRANSFORMATIONS, TYPES_AUTO, TYPES_STATUT, app, date_fr,
                 dossier_logos, exercice_courant, get_rs_options, get_societe, get_tva_options, go, logo_pret, nb,
                 noter_suppression, one, q, rows, tnd, to_date, to_exercice, to_num)
from montant_lettres import montant_en_lettres

EPS = 0.0005                      # un demi-millime : seuil d'égalité entre deux montants
MAX_PIECE = 10 * 1024 * 1024      # taille maximale d'une pièce jointe
MAX_PIECES = 20                   # nombre maximal de pièces par document

app.add_template_filter(fichiers.taille_lisible, 'taille')


# ─── LECTURE D'UN DOCUMENT AVEC TOUS SES MONTANTS ─────────────────────────────
# Tout est calculé par PostgreSQL, à un seul endroit :
#   total_net        montant du document (TTC + timbre)
#   avoirs_net       avoirs créés à partir de ce document
#   du               total_net - avoirs_net
#   regle            règlements enregistrés, retenues à la source comprises
#   reste            du - regle
#   rs_attendue      retenue à la source prévue (taux du document appliqué au TTC)
#   rs_tva_attendue  retenue de TVA prévue (taux appliqué à la TVA)
#   rs_restante      retenue prévue et pas encore constatée
#   net_restant      argent restant réellement à encaisser ou à verser
#   echeance_eff     échéance saisie, sinon date du document + délai de paiement par défaut
DOC_SELECT = """
    SELECT d.*, (d.timbre > 0) AS avec_timbre,
           t.raison_sociale AS client_nom, t.matricule_fiscal AS client_mf,
           t.adresse AS client_adresse, t.tel AS client_tel, t.email AS client_email,
           COALESCE(t.sans_relance, FALSE) AS client_sans_relance,
           COALESCE(t.rs_taux, 0) AS client_rs_taux,
           m.total_ht, m.total_tva, m.total_ttc, m.total_net,
           m.avoirs_net, m.regle, m.rs_faite, m.rs_tva_faite, m.dernier_reglement,
           c.rs_attendue, c.rs_tva_attendue,
           (m.total_net - m.avoirs_net) AS du,
           e.reste, f.rs_restante, h.rs_tva_restante,
           (e.reste - f.rs_restante - h.rs_tva_restante) AS net_restant,
           COALESCE(d.date_echeance, d.date_doc + s.delai_paiement) AS echeance_eff
    FROM documents d
    LEFT JOIN tiers t ON t.id = d.tiers_id
    LEFT JOIN v_totaux v ON v.document_id = d.id
    LEFT JOIN v_avoirs_lies av ON av.document_id = d.id
    LEFT JOIN v_regle r ON r.document_id = d.id
    CROSS JOIN societe s
    CROSS JOIN LATERAL (
        SELECT COALESCE(v.ht, 0) AS total_ht, COALESCE(v.tva, 0) AS total_tva,
               COALESCE(v.ttc, 0) AS total_ttc, COALESCE(v.ttc, 0) + d.timbre AS total_net,
               COALESCE(av.net, 0) AS avoirs_net, COALESCE(av.ttc, 0) AS av_ttc,
               COALESCE(av.tva, 0) AS av_tva, COALESCE(av.timbre, 0) AS av_timbre,
               COALESCE(r.regle, 0) AS regle, COALESCE(r.rs_faite, 0) AS rs_faite,
               COALESCE(r.rs_tva_faite, 0) AS rs_tva_faite, r.dernier_reglement) m
    CROSS JOIN LATERAL (
        SELECT GREATEST(0, ROUND((m.total_ttc - m.av_ttc
                   + CASE WHEN s.rs_base_timbre THEN d.timbre - m.av_timbre ELSE 0 END)
                   * d.rs_taux / 100, 3)) AS rs_attendue,
               GREATEST(0, ROUND((m.total_tva - m.av_tva) * d.rs_tva_taux / 100, 3)) AS rs_tva_attendue) c
    CROSS JOIN LATERAL (SELECT m.total_net - m.avoirs_net - m.regle AS reste) e
    CROSS JOIN LATERAL (SELECT GREATEST(0, LEAST(c.rs_attendue - m.rs_faite, e.reste)) AS rs_restante) f
    CROSS JOIN LATERAL (SELECT GREATEST(0, LEAST(c.rs_tva_attendue - m.rs_tva_faite,
                                                 e.reste - f.rs_restante)) AS rs_tva_restante) h
"""


def load_doc(did):
    doc = one(DOC_SELECT + " WHERE d.id=%s", (did,))
    if not doc:
        abort(404)
    return doc


def etat(d):
    """État affiché d'un document : (clé, libellé)."""
    if d['statut'] == 'annule':
        k = 'annule'
    elif d['type'] in TYPES_STATUT:
        if d['statut'] == 'paye':
            k = 'paye'
        elif d['echeance_eff'] and d['echeance_eff'] < date.today() and d['reste'] > EPS:
            k = 'retard'
        elif d['regle'] > EPS or d['avoirs_net'] > EPS:
            k = 'partiel'
        else:
            k = 'en_cours'
    elif d['type'] in TRANSFORMATIONS:
        k = 'valide' if d['statut'] == 'valide' else 'en_cours'
    else:
        k = 'emis'
    return k, ETATS[k]


app.add_template_global(etat, 'etat')


def sync_statut(did):
    """Recalcule « payé » ou « en cours » d'après les règlements et les avoirs liés."""
    d = one(DOC_SELECT + " WHERE d.id=%s", (did,))
    if d and d['type'] in TYPES_STATUT and d['statut'] != 'annule':
        nouveau = 'paye' if d['total_net'] > EPS and d['reste'] <= EPS else 'en_cours'
        if nouveau != d['statut']:
            q("UPDATE documents SET statut=%s, updated_at=now() WHERE id=%s", (nouveau, did))
            d['statut'] = nouveau
    return d


def retenue_manquante(doc):
    """Retenues prévues sur un document SOLDÉ et jamais constatées : (retenue à la source, retenue de TVA).

    Cas typique : facture réglée en entier (« payé comptant »), puis taux de retenue choisi après coup. Rien ne reste
    dû, donc la retenue ne peut plus suivre un règlement : elle n'apparaît pas dans l'état des retenues tant qu'elle
    n'est pas constatée (bouton « Constater la retenue » sur la fiche du document).
    """
    if doc['type'] not in TYPES_STATUT or doc['statut'] == 'annule' or doc['reste'] > EPS:
        return 0.0, 0.0
    return (round(max(0.0, doc['rs_attendue'] - doc['rs_faite']), 3),
            round(max(0.0, doc['rs_tva_attendue'] - doc['rs_tva_faite']), 3))


def load_totaux(doc):
    lignes = rows("SELECT * FROM v_lignes WHERE document_id=%s ORDER BY ordre, id", (doc['id'],))
    par_taux = {}
    for l in lignes:
        l['ttc'] = round(l['ht'] + l['mt_tva'], 3)
        t = par_taux.setdefault(l['tva'], {'taux': l['tva'], 'base': 0.0, 'tva': 0.0})
        t['base'] += l['ht']
        t['tva'] += l['mt_tva']
    net = round(doc['total_net'], 3)
    rs, rs_tva = round(doc['rs_attendue'], 3), round(doc['rs_tva_attendue'], 3)
    return {'ht': round(doc['total_ht'], 3), 'tva': round(doc['total_tva'], 3),
            'ttc': round(doc['total_ttc'], 3), 'timbre': doc['timbre'], 'net': net,
            'rs': rs, 'rs_tva': rs_tva, 'net_apres_retenue': round(net - rs - rs_tva, 3),
            'lignes': lignes,
            'par_taux': [dict(t, base=round(t['base'], 3), tva=round(t['tva'], 3))
                         for _, t in sorted(par_taux.items())],
            'net_lettres': montant_en_lettres(net)}


def periode_args():
    """Période demandée dans l'adresse (?du=…&au=…) ; par défaut, le mois en cours."""
    auj = date.today()
    du = to_date(request.args.get('du')) or auj.replace(day=1)
    au = to_date(request.args.get('au')) or du.replace(day=monthrange(du.year, du.month)[1])
    if au < du:
        du, au = au, du
    return du, au


def mois_de_l_annee(annee):
    return [(date(annee, m, 1), date(annee, m, monthrange(annee, m)[1])) for m in range(1, 13)]


def synthese(du, au):
    """Chiffres HT / TVA des ventes et achats sur une période (hors documents annulés)."""
    res = {s: {'ht': 0.0, 'tva': 0.0, 'par_taux': {}} for s in ('vente', 'achat')}
    for r in rows("""
            SELECT d.type, l.tva AS taux, SUM(l.ht) AS base, SUM(l.mt_tva) AS tva
            FROM v_lignes l JOIN documents d ON d.id = l.document_id
            WHERE d.statut <> 'annule' AND d.type IN ('facture', 'avoir', 'achat', 'avoir_achat')
              AND d.date_doc BETWEEN %s AND %s
            GROUP BY d.type, l.tva""", (du, au)):
        dt = DOC_TYPES[r['type']]
        s = res[dt['sens']]
        t = s['par_taux'].setdefault(r['taux'], {'taux': r['taux'], 'base': 0.0, 'tva': 0.0})
        t['base'] += dt['signe'] * r['base']
        t['tva'] += dt['signe'] * r['tva']
        s['ht'] += dt['signe'] * r['base']
        s['tva'] += dt['signe'] * r['tva']
    for s in res.values():
        s['ht'] = round(s['ht'], 3)
        s['tva'] = round(s['tva'], 3)
        s['par_taux'] = [dict(t, base=round(t['base'], 3), tva=round(t['tva'], 3))
                         for _, t in sorted(s['par_taux'].items())]
    res['solde'] = round(res['vente']['tva'] - res['achat']['tva'], 3)
    return res


# ─── RÈGLEMENTS ───────────────────────────────────────────────────────────────
def enregistrer_reglement(doc, montant, mode, jour, reference='', note='', avec_retenue=True):
    """Ajoute un règlement et, si demandé, la retenue à la source qui l'accompagne.

    Renvoie (True, [(mode, montant), …]) ou (False, message d'erreur).
    La retenue suit le règlement : entière s'il solde le document, proportionnelle sinon.
    """
    if doc['type'] not in TYPES_STATUT:
        return False, 'Ce type de document ne se règle pas.'
    if doc['statut'] == 'annule':
        return False, 'Ce document est annulé : aucun règlement possible.'
    if mode not in MODES_REGLEMENT:
        return False, 'Mode de règlement inconnu.'
    montant = round(montant, 3)
    if montant <= 0:
        return False, 'Le montant doit être supérieur à zéro.'
    reste = round(doc['reste'], 3)
    if montant > reste + EPS:
        return False, f'Le montant dépasse le reste dû ({tnd(max(reste, 0))} TND).'
    lignes = [(mode, montant, reference, note)]
    if avec_retenue and mode not in MODES_RETENUE:
        net_restant = doc['net_restant']
        if montant >= net_restant - EPS:
            part = 1.0                                   # ce règlement solde le document
        else:
            part = montant / net_restant
        plafond = max(0.0, reste - montant)
        rs = min(round(doc['rs_restante'] * part, 3), round(plafond, 3))
        rs_tva = min(round(doc['rs_tva_restante'] * part, 3), round(max(0.0, plafond - rs), 3))
        lignes += lignes_retenue(doc, rs, rs_tva)
    inserer_reglements(doc, jour, lignes)
    return True, [(m, mt) for m, mt, _, _ in lignes]


def lignes_retenue(doc, rs, rs_tva):
    """Lignes de règlement d'une retenue (et d'une retenue de TVA), avec la note qui rappelle le taux."""
    lignes = []
    if rs > EPS:
        lignes.append(('retenue', rs, '', f"Retenue à la source {nb(doc['rs_taux'])} %"))
    if rs_tva > EPS:
        lignes.append(('retenue_tva', rs_tva, '', f"Retenue de TVA {nb(doc['rs_tva_taux'])} %"))
    return lignes


def inserer_reglements(doc, jour, lignes):
    """Enregistre des lignes de règlement [(mode, montant, référence, note)] à la date indiquée."""
    auteur = g.user['username'] if g.get('user') else 'automate'
    achat = DOC_TYPES[doc['type']]['sens'] == 'achat'
    for m, mt, ref, nt in lignes:
        rid = one("""INSERT INTO reglements (document_id, date_reglement, montant, mode, reference, note, cree_par)
                     VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                  (doc['id'], jour, mt, m, ref, nt, auteur))['id']
        if achat and m in MODES_RETENUE and not ref:
            # C'est nous qui retenons : le certificat remis au fournisseur reçoit un numéro
            q("""UPDATE reglements SET reference = 'RS-' || to_char(date_reglement, 'YYYY') || '-'
                     || lpad(id::text, 5, '0') WHERE id=%s""", (rid,))


# ─── NUMÉROTATION ET SAISIE ───────────────────────────────────────────────────
def next_numero(doc_type, exercice):
    """Prochain numéro libre : (numero, seq). Respecte le « premier numéro » de l'exercice."""
    soc = get_societe()
    prefix = soc.get('prefix_' + doc_type) or doc_type[:2].upper()
    fmt = soc['num_format'] if soc['num_format'] in dict(NUM_FORMATS) else NUM_FORMATS[0][0]
    ex = one("SELECT debut_num FROM exercices WHERE annee=%s", (exercice,))
    debut = ex['debut_num'] if ex else 1
    seq = one("SELECT COALESCE(MAX(seq), 0) + 1 AS n FROM documents WHERE type=%s AND exercice=%s",
              (doc_type, exercice))['n']
    seq = max(seq, debut)
    while True:
        cand = fmt.format(prefix=prefix, year=exercice, year_short=exercice[-2:], num=seq)
        if not one("SELECT 1 AS x FROM documents WHERE type=%s AND numero=%s", (doc_type, cand)):
            return cand, seq
        seq += 1


def verrou_numerotation():
    """Sérialise l'attribution des numéros jusqu'à la fin de la transaction.
    Un verrou par société : la numérotation de l'une ne fait jamais attendre l'autre."""
    q("SELECT pg_advisory_xact_lock(871235, %s)", (g.espace['id'],))


def form_lignes(f):
    idx = sorted({int(m.group(1)) for k in f if (m := re.fullmatch(r'desc_(\d+)', k))})
    out = []
    for i in idx:
        desc = f.get(f'desc_{i}', '').strip()
        if not desc:
            continue
        out.append((desc,
                    to_num(f.get(f'qte_{i}'), 1, lo=0),
                    to_num(f.get(f'pu_{i}'), 0, lo=0),
                    to_num(f.get(f'tva_{i}'), 19, lo=0, hi=100),
                    to_num(f.get(f'remise_{i}'), 0, lo=0, hi=100)))
    return out


def save_lignes(doc_id, lignes):
    q("DELETE FROM lignes WHERE document_id=%s", (doc_id,))
    for n, (desc, qte, pu, tva, remise) in enumerate(lignes):
        q("""INSERT INTO lignes (document_id, ordre, description, quantite, prix_unitaire, tva, remise)
             VALUES (%s,%s,%s,%s,%s,%s,%s)""", (doc_id, n, desc, qte, pu, tva, remise))


def copy_lignes(src_id, dst_id):
    q("""INSERT INTO lignes (document_id, ordre, description, quantite, prix_unitaire, tva, remise)
         SELECT %s, ordre, description, quantite, prix_unitaire, tva, remise
         FROM lignes WHERE document_id=%s""", (dst_id, src_id))


def form_tiers_id(f, doc_type):
    """Le tiers doit exister et être du bon type (client / fournisseur)."""
    tid = f.get('client_id', '')
    if not tid.isdigit():
        return None
    t = one("SELECT id FROM tiers WHERE id=%s AND type=%s", (int(tid), DOC_TYPES[doc_type]['tiers']))
    return t['id'] if t else None


def liste_tiers(doc_type):
    return rows("SELECT id, raison_sociale, matricule_fiscal, adresse, tel, rs_taux FROM tiers "
                "WHERE type=%s ORDER BY raison_sociale", (DOC_TYPES[doc_type]['tiers'],))


def doc_type_arg(val):
    if val not in DOC_TYPES:
        abort(404)
    return val


def _origine_valide(val, doc_type):
    """Document d'origine d'une transformation (devis → facture…), s'il autorise ce type."""
    if not str(val or '').isdigit():
        return None
    o = one(DOC_SELECT + " WHERE d.id=%s", (int(val),))
    return o if o and doc_type in TRANSFORMATIONS.get(o['type'], ()) else None


def _doc_form_valeurs(f, doc_type):
    d = to_date(f.get('date_doc')) or date.today()
    payable = doc_type in TYPES_STATUT
    return {
        'tiers_id': form_tiers_id(f, doc_type),
        'date_doc': d,
        'date_echeance': to_date(f.get('date_echeance')),
        'exercice': to_exercice(f.get('exercice'), d.year),
        'notes': f.get('notes', '').strip(),
        'timbre': get_societe()['timbre'] if f.get('avec_timbre') else 0,
        # La retenue à la source ne concerne que les documents qui se règlent
        'rs_taux': round(to_num(f.get('rs_taux'), 0, lo=0, hi=100), 2) if payable else 0,
        'rs_tva_taux': round(to_num(f.get('rs_tva_taux'), 0, lo=0, hi=100), 2) if payable else 0,
    }


def _avertir_doublon(doc_type, numero, tiers_id, sauf=0):
    """Une facture d'achat saisie deux fois est l'erreur la plus courante : on la signale."""
    if doc_type in TYPES_AUTO:
        return
    if one("""SELECT 1 AS x FROM documents WHERE type=%s AND numero=%s AND id <> %s
              AND tiers_id IS NOT DISTINCT FROM %s LIMIT 1""", (doc_type, numero, sauf, tiers_id)):
        flash(f"Attention : un autre document « {DOC_TYPES[doc_type]['label']} » porte déjà le numéro "
              f"{numero} pour ce fournisseur.", 'warning')


def _catalogue(doc_type):
    achat = DOC_TYPES[doc_type]['sens'] == 'achat'
    return [{'d': a['designation'], 'r': a['reference'], 'tva': a['tva'],
             'pu': a['prix_achat'] if achat else a['prix_vente']}
            for a in rows("""SELECT reference, designation, prix_vente, prix_achat, tva
                             FROM articles WHERE actif ORDER BY designation""")]


def _render_doc_form(doc, lignes, doc_type, exercice, numero, origine=None, **scan):
    """Formulaire de saisie d'un document. scan : pour une facture d'achat scannée (vues_scans.py), le scan, ce que
    la lecture y a trouvé et les valeurs à montrer (scan, lu, pre, images_pdf)."""
    base = doc or origine
    rs_options = get_rs_options()
    rs = (doc['rs_taux'] if doc else (base['client_rs_taux'] if base else 0)) if doc_type in TYPES_STATUT else 0
    pre = scan.get('pre')
    return render_template('document_form.html', doc=doc, lignes=lignes, origine=origine,
                           doc_type=doc_type,
                           exercice=exercice, numero=numero, clients=liste_tiers(doc_type),
                           tiers_sel=pre['tiers'] if pre else (base['tiers_id'] if base else None),
                           notes=pre['notes'] if pre else (doc['notes'] if doc else (origine['notes'] if origine else '')),
                           rs_sel=rs, rs_tva_sel=doc['rs_tva_taux'] if doc else 0,
                           rs_options=rs_options, catalogue=_catalogue(doc_type),
                           cabinet=get_societe(), TVA_OPTIONS=get_tva_options(),
                           scan=scan.get('scan'), lu=scan.get('lu'), pre=pre, images_pdf=scan.get('images_pdf', False))


def formulaire_document(doc_type, exercice, **scan):
    """Formulaire d'un nouveau document rempli d'avance (facture d'achat scannée : voir vues_scans.scan_new)."""
    pre = scan['pre']
    return _render_doc_form(None, pre['lignes'], doc_type, exercice, pre['numero'], **scan)


# ─── LISTE ────────────────────────────────────────────────────────────────────
@app.route('/documents')
def documents():
    a = request.args
    doc_type = doc_type_arg(a.get('type', 'facture'))
    filtre = a.get('statut', '')
    exercice = a.get('exercice', exercice_courant())
    client_id = a.get('client_id', '')
    date_debut, date_fin = to_date(a.get('date_debut')), to_date(a.get('date_fin'))
    sql, params = DOC_SELECT + " WHERE d.type=%s", [doc_type]
    if exercice:
        sql += " AND d.exercice=%s"
        params.append(exercice)
    if filtre == 'retard':
        sql += """ AND d.statut = 'en_cours' AND e.reste > 0.0005
                   AND COALESCE(d.date_echeance, d.date_doc + s.delai_paiement) < %s"""
        params.append(date.today())
    elif filtre in ('en_cours', 'paye', 'annule', 'valide'):
        sql += " AND d.statut=%s"
        params.append(filtre)
    else:
        filtre = ''
    if client_id.isdigit():
        sql += " AND d.tiers_id=%s"
        params.append(int(client_id))
    if date_debut:
        sql += " AND d.date_doc>=%s"
        params.append(date_debut)
    if date_fin:
        sql += " AND d.date_doc<=%s"
        params.append(date_fin)
    docs = rows(sql + " ORDER BY d.date_doc DESC, d.id DESC", params)
    actifs = [d for d in docs if d['statut'] != 'annule']
    totaux = {k: round(sum(d[k] for d in actifs), 3)
              for k in ('total_ht', 'total_tva', 'total_net', 'reste')}
    exercices = sorted({r['annee'] for r in rows(
        "SELECT annee FROM exercices UNION SELECT exercice FROM documents WHERE exercice <> ''")}
        | {exercice_courant()}, reverse=True)
    return render_template('documents.html', docs=docs, doc_type=doc_type, totaux=totaux,
                           statut=filtre, exercice=exercice, exercices=exercices,
                           clients=liste_tiers(doc_type), client_id=client_id,
                           date_debut=date_debut or '', date_fin=date_fin or '')


# ─── CRÉATION, MODIFICATION, SUPPRESSION ──────────────────────────────────────
class SaisieRefusee(Exception):
    """Le formulaire d'un document est refusé ; le message, à afficher tel quel, dit pourquoi."""


def creer_document(f, doc_type, envoyes, tiers_id=None):
    """Crée un document d'après le formulaire de saisie f et les fichiers joints. Renvoie (identifiant, message
    « … enregistré. » à afficher) ; lève SaisieRefusee si le formulaire ne peut pas être enregistré.
    tiers_id : tiers à retenir à la place de celui du formulaire (fournisseur créé au passage : vues_scans.py)."""
    v = _doc_form_valeurs(f, doc_type)
    if tiers_id is not None:
        v['tiers_id'] = tiers_id
    origine = _origine_valide(f.get('origine_id'), doc_type)
    if doc_type in TYPES_AUTO:
        verrou_numerotation()
        numero, seq = next_numero(doc_type, v['exercice'])
    else:
        numero, seq = f.get('numero', '').strip()[:40], None
        if not numero:
            raise SaisieRefusee('Le numéro du document du fournisseur est obligatoire.')
        _avertir_doublon(doc_type, numero, v['tiers_id'])
    doc_id = one("""
        INSERT INTO documents (type, numero, seq, tiers_id, date_doc, date_echeance, exercice,
                               statut, notes, timbre, rs_taux, rs_tva_taux, origine_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,'en_cours',%s,%s,%s,%s,%s) RETURNING id""",
        (doc_type, numero, seq, v['tiers_id'], v['date_doc'], v['date_echeance'],
         v['exercice'], v['notes'], v['timbre'],
         v['rs_taux'], v['rs_tva_taux'], origine['id'] if origine else None))['id']
    save_lignes(doc_id, form_lignes(f))
    if origine:
        if origine['type'] in TYPES_STATUT:
            sync_statut(origine['id'])          # un avoir lié diminue ce qui reste dû
        else:
            q("UPDATE documents SET statut='valide', updated_at=now() WHERE id=%s", (origine['id'],))
    message = f"{DOC_TYPES[doc_type]['label']} {numero} enregistré."
    # « Payé comptant » : le règlement complet est enregistré dans la foulée
    mode = f.get('paiement_comptant', '')
    if doc_type in TYPES_STATUT and mode in MODES_REGLEMENT and mode not in MODES_RETENUE:
        doc = load_doc(doc_id)
        if doc['net_restant'] > EPS:
            ok, res = enregistrer_reglement(doc, doc['net_restant'], mode, v['date_doc'],
                                            note='Payé comptant')
            if ok:
                message += f" Règlement de {tnd(res[0][1])} TND enregistré."
    ok_pieces, erreurs = ajouter_pieces(doc_id, envoyes)
    if ok_pieces:
        message += f' {ok_pieces} pièce(s) jointe(s).'
    for e in erreurs:
        flash(e, 'error')
    sync_statut(doc_id)
    return doc_id, message


@app.route('/documents/new', methods=['GET', 'POST'])
def document_new():
    if request.method == 'POST':
        f = request.form
        doc_type = doc_type_arg(f.get('type', 'facture'))
        try:
            doc_id, message = creer_document(f, doc_type, request.files.getlist('pieces'))
        except SaisieRefusee as e:
            flash(str(e), 'error')
            origine = _origine_valide(f.get('origine_id'), doc_type)
            return go(f'/documents/new?type={doc_type}'
                      + (f"&depuis={origine['id']}" if origine else ''))
        flash(message, 'success')
        return go(f'/documents/{doc_id}')
    doc_type = doc_type_arg(request.args.get('type', 'facture'))
    exercice = exercice_courant()
    numero = next_numero(doc_type, exercice)[0] if doc_type in TYPES_AUTO else ''
    origine = _origine_valide(request.args.get('depuis'), doc_type)
    lignes = rows("SELECT * FROM v_lignes WHERE document_id=%s ORDER BY ordre, id",
                  (origine['id'],)) if origine else []
    return _render_doc_form(None, lignes, doc_type, exercice, numero, origine=origine)


@app.route('/documents/<int:did>')
def document_view(did):
    doc = load_doc(did)
    origine = one("SELECT id, type, numero FROM documents WHERE id=%s", (doc['origine_id'],)) \
        if doc['origine_id'] else None
    derives = rows("SELECT id, type, numero FROM documents WHERE origine_id=%s ORDER BY id", (did,))
    reglements = rows("SELECT * FROM reglements WHERE document_id=%s ORDER BY date_reglement, id",
                      (did,)) if doc['type'] in TYPES_STATUT else []
    pieces = rows("""SELECT id, nom, mime, taille, ajoute_par, created_at FROM pieces
                     WHERE document_id=%s ORDER BY id""", (did,))
    envois = rows("SELECT * FROM envois WHERE document_id=%s ORDER BY id DESC LIMIT 20", (did,))
    objet, message = modele_courriel(doc)
    return render_template('document_view.html', doc=doc, totaux=load_totaux(doc),
                           cabinet=get_societe(), origine=origine, derives=derives,
                           reglements=reglements, pieces=pieces, envois=envois, manque=retenue_manquante(doc),
                           courriel_objet=objet, courriel_message=message, note_signature=note_signature(),
                           pdf_ok=pdf.disponible(), sens=DOC_TYPES[doc['type']]['sens'])


@app.route('/documents/<int:did>/edit', methods=['GET', 'POST'])
def document_edit(did):
    doc = load_doc(did)
    if doc['verrouille']:
        flash('Ce document est verrouillé et ne peut pas être modifié.', 'error')
        return go(f'/documents/{did}')
    doc_type = doc['type']
    if request.method == 'POST':
        f = request.form
        v = _doc_form_valeurs(f, doc_type)
        numero = doc['numero']
        if doc_type not in TYPES_AUTO:          # numéro du fournisseur : saisi à la main
            numero = f.get('numero', '').strip()[:40] or numero
            _avertir_doublon(doc_type, numero, v['tiers_id'], sauf=did)
        q("""UPDATE documents SET tiers_id=%s, date_doc=%s, date_echeance=%s, exercice=%s,
                 notes=%s, timbre=%s, numero=%s, rs_taux=%s,
                 rs_tva_taux=%s, updated_at=now() WHERE id=%s""",
          (v['tiers_id'], v['date_doc'], v['date_echeance'], v['exercice'], v['notes'],
           v['timbre'], numero, v['rs_taux'], v['rs_tva_taux'], did))
        save_lignes(did, form_lignes(f))
        ok_pieces, erreurs = ajouter_pieces(did, request.files.getlist('pieces'))
        for e in erreurs:
            flash(e, 'error')
        apres = sync_statut(did)
        if doc['origine_id'] and doc_type in ('avoir', 'avoir_achat'):
            sync_statut(doc['origine_id'])       # l'avoir modifié change le reste dû de la facture
        if apres and doc_type in TYPES_STATUT and apres['reste'] < -EPS:
            flash(f"Attention : les règlements dépassent le nouveau montant de "
                  f"{tnd(-apres['reste'])} TND.", 'warning')
        if apres and sum(retenue_manquante(apres)) > EPS:
            # Taux de retenue choisi sur un document déjà soldé : la retenue ne suivra aucun règlement
            flash(f"La retenue prévue ({tnd(sum(retenue_manquante(apres)))} TND) n'est pas constatée : ce document était "
                  f"déjà soldé. Si elle a bien été retenue, cliquez « Constater la retenue » dans les règlements.", 'warning')
        flash(f"{DOC_TYPES[doc_type]['label']} {numero} mis à jour.", 'success')
        return go(f'/documents/{did}')
    lignes = rows("SELECT * FROM v_lignes WHERE document_id=%s ORDER BY ordre, id", (did,))
    return _render_doc_form(doc, lignes, doc_type, doc['exercice'], doc['numero'])


def _les_reglements(doc):
    """« 1 règlement (1 548.000 TND) » / « 2 règlements (1 548.000 TND) » : ce qui empêche de supprimer ou d'annuler."""
    n = one("SELECT COUNT(*) AS n FROM reglements WHERE document_id=%s", (doc['id'],))['n']
    return f"{n} règlement{'s' if n > 1 else ''} ({tnd(doc['regle'])} TND)"


@app.route('/documents/<int:did>/delete', methods=['POST'])
def document_delete(did):
    doc = load_doc(did)
    label = DOC_TYPES[doc['type']]['label']
    if doc['verrouille']:
        flash('Ce document est verrouillé et ne peut pas être supprimé.', 'error')
        return go(f'/documents/{did}')
    avec = ''
    if doc['regle'] > EPS:
        # Les règlements (l'argent reçu ou versé) partent avec le document, mais seulement si la confirmation qui les
        # annonce a été acceptée sur la fiche (champ avec_reglements) : jamais par un envoi qui ne les aurait pas montrés.
        if request.form.get('avec_reglements') != '1':
            flash(f"Suppression impossible : {label.lower()} {doc['numero']} porte {_les_reglements(doc)}. "
                  "Utilisez la corbeille en haut de la fiche : elle propose de supprimer le document avec ses règlements.",
                  'error')
            return go(f'/documents/{did}')
        avec = f" avec {_les_reglements(doc)}"
        q("DELETE FROM reglements WHERE document_id=%s", (did,))
    q("DELETE FROM documents WHERE id=%s", (did,))
    if doc['origine_id'] and doc['type'] in ('avoir', 'avoir_achat'):
        sync_statut(doc['origine_id'])
    # Le message est aussi la ligne du journal de sécurité (voir app.auditer) : il garde la trace des règlements effacés
    flash(f"{label} {doc['numero']} supprimé{avec}.", 'warning')
    # Retour en arrière sur la fiche supprimée (flèche du navigateur) : ramené à cette liste, sans page d'erreur
    noter_suppression(f'/documents/{did}', f"/documents?type={doc['type']}", f"{label} {doc['numero']}")
    return go(f"/documents?type={doc['type']}")


@app.route('/documents/<int:did>/verrouiller', methods=['POST'])
def document_verrouiller(did):
    doc = load_doc(did)
    verrou = request.form.get('verrouille') == '1'
    if verrou == bool(doc['verrouille']):           # double clic, ou page restée ouverte : rien à changer
        return go(f'/documents/{did}')
    # Tout le monde peut verrouiller (valider) ; déverrouiller rouvre la modification et la suppression d'un document
    # validé : réservé aux administrateurs. Les messages sont aussi les lignes du journal de sécurité (app.auditer),
    # au nom du compte : « Refus » pour la tentative, « Modification » pour le déverrouillage.
    if not verrou and g.user['role'] != 'admin':
        flash(f"Seul un administrateur peut déverrouiller {doc['numero']}. "
              "Pour corriger une facture déjà remise au client, faites un avoir.", 'error')
        return go(f'/documents/{did}')
    q("UPDATE documents SET verrouille=%s, updated_at=now() WHERE id=%s", (verrou, did))
    flash(f"{doc['numero']} verrouillé — plus de modification possible." if verrou
          else f"{doc['numero']} déverrouillé : il peut de nouveau être modifié et supprimé.",
          'success' if verrou else 'warning')
    return go(f'/documents/{did}')


@app.route('/documents/<int:did>/annuler', methods=['POST'])
def document_annuler(did):
    """Annule une facture (elle sort de la TVA et des impayés) ou la réactive."""
    doc = load_doc(did)
    label = DOC_TYPES[doc['type']]['label']
    if doc['type'] not in TYPES_STATUT:
        abort(400)
    if request.form.get('annuler') == '1':
        if doc['regle'] > EPS:
            flash(f"Annulation impossible : {label.lower()} {doc['numero']} porte {_les_reglements(doc)}. "
                  "Supprimez-les d'abord dans « Règlements », plus bas sur cette fiche, ou créez un avoir.", 'error')
        else:
            q("UPDATE documents SET statut='annule', updated_at=now() WHERE id=%s", (did,))
            flash(f"{label} {doc['numero']} annulé.", 'warning')
    elif doc['statut'] == 'annule':
        q("UPDATE documents SET statut='en_cours', updated_at=now() WHERE id=%s", (did,))
        sync_statut(did)
        flash(f"{label} {doc['numero']} réactivé.", 'success')
    return go(f'/documents/{did}')


# ─── CHAÎNE DES DOCUMENTS : devis → commande → livraison → facture → avoir ────
@app.route('/documents/<int:did>/transformer/<cible>', methods=['POST'])
def document_transformer(did, cible):
    doc = load_doc(did)
    if cible not in TRANSFORMATIONS.get(doc['type'], ()):
        abort(400)
    if doc['statut'] == 'annule':
        flash('Un document annulé ne peut pas être transformé.', 'error')
        return go(f'/documents/{did}')
    avoir = cible in ('avoir', 'avoir_achat')
    if cible not in TYPES_AUTO and not avoir:
        # Facture d'achat : son numéro est celui du fournisseur, il faut passer par la saisie
        return go(f'/documents/new?type={cible}&depuis={did}')
    source, dest = DOC_TYPES[doc['type']]['label'], DOC_TYPES[cible]['label']
    if cible in TYPES_AUTO:
        exercice = exercice_courant()
        verrou_numerotation()
        numero, seq = next_numero(cible, exercice)
    else:
        exercice, numero, seq = doc['exercice'], f"AV-{doc['numero']}"[:40], None
    if cible == 'facture':
        timbre = get_societe()['timbre']         # une facture porte le timbre fiscal par défaut
    elif cible == 'livraison':
        timbre = 0
    else:
        timbre = doc['timbre']
    new_id = one("""
        INSERT INTO documents (type, numero, seq, tiers_id, date_doc, exercice, statut, notes,
                               timbre, origine_id, rs_taux)
        VALUES (%s,%s,%s,%s,%s,%s,'en_cours',%s,%s,%s,%s) RETURNING id""",
        (cible, numero, seq, doc['tiers_id'], date.today(), exercice,
         f"Avoir sur {source.lower()} n° {doc['numero']}" if avoir else doc['notes'],
         timbre, did, doc['client_rs_taux'] if cible == 'facture' else 0))['id']
    copy_lignes(did, new_id)
    if doc['type'] in TYPES_STATUT:
        sync_statut(did)                         # l'avoir diminue ce qui reste dû sur la facture
    else:
        q("UPDATE documents SET statut='valide', updated_at=now() WHERE id=%s", (did,))
    flash(f"{dest} {numero} créé à partir de {source.lower()} {doc['numero']}."
          + (" Ajustez les lignes si l'avoir est partiel." if avoir else ''), 'success')
    return go(f'/documents/{new_id}')


# ─── IMPRESSION ET PDF ────────────────────────────────────────────────────────
def empreinte_script(texte):
    """Empreinte d'un script, pour la règle de sécurité d'une page : seul ce texte-là peut s'y exécuter.
    Dans le fichier PDF, c'est le petit script qui resserre un document pour qu'il tienne sur une feuille."""
    return 'sha256-' + base64.b64encode(hashlib.sha256(str(texte).encode('utf-8')).digest()).decode('ascii')


app.add_template_filter(empreinte_script, 'empreinte')


def _impression(doc, sans_prix=None):
    if sans_prix is None:
        sans_prix = doc['type'] == 'livraison'
    societe = get_societe()
    # logo_pret : le logo est repris en bas de page (à la place du nom) seulement s'il a été préparé — voir logo.py
    return {'doc': doc, 'totaux': load_totaux(doc), 'cabinet': societe, 'sans_prix': sans_prix,
            'logo_pret': logo_pret(societe['logo_url'])}


@app.route('/documents/<int:did>/pdf')
def document_pdf(did):
    doc = load_doc(did)
    if doc['type'] not in TYPES_AUTO:
        abort(404)                       # une facture d'achat est émise par le fournisseur
    sans_prix = doc['type'] == 'livraison' and request.args.get('prix') != '1'
    return render_template('document_pdf.html', **_impression(doc, sans_prix=sans_prix))


def logo_inline():
    """Logo intégré à la page (le PDF est fabriqué hors du site, sans accès à /logo/…)."""
    url = get_societe()['logo_url'] or ''
    if url.startswith('https://'):
        return url
    m = RE_LOGO.fullmatch(url)
    if not m:
        return ''
    try:
        with open(os.path.join(dossier_logos(), m.group('fichier')), 'rb') as f:
            data = f.read()
    except OSError:
        return ''
    mime = {'png': 'image/png', 'jpg': 'image/jpeg', 'gif': 'image/gif', 'webp': 'image/webp'}[m.group('ext')]
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def pdf_document(doc, sans_prix=None):
    """Fichier PDF du document (octets), identique à la page d'impression."""
    html = render_template('document_pdf.html', pour_pdf=True, logo_src=logo_inline(),
                           **_impression(doc, sans_prix=sans_prix))
    return pdf.html_vers_pdf(html)


def nom_pdf(doc):
    label = re.sub(r'[^A-Za-z0-9]+', '-', DOC_TYPES[doc['type']]['label']
                   .replace('é', 'e').replace("'", ' ')).strip('-')
    return f"{label}-{re.sub(r'[^A-Za-z0-9._-]+', '-', doc['numero'])}.pdf"


@app.route('/documents/<int:did>/fichier.pdf')
def document_fichier_pdf(did):
    doc = load_doc(did)
    if doc['type'] not in TYPES_AUTO:
        abort(404)
    try:
        data = pdf_document(doc)
    except pdf.PdfIndisponible as e:
        flash(f'PDF indisponible : {e}', 'error')
        return go(f'/documents/{did}')
    return send_file(io.BytesIO(data), mimetype='application/pdf', as_attachment=True,
                     download_name=nom_pdf(doc))


def variables_courriel(doc):
    label = DOC_TYPES[doc['type']]['label']
    retard = (date.today() - doc['echeance_eff']).days if doc['echeance_eff'] else 0
    return {'type': label, 'type_min': label[0].lower() + label[1:], 'numero': doc['numero'],
            'date': date_fr(doc['date_doc']), 'echeance': date_fr(doc['echeance_eff']),
            'montant': tnd(doc['total_net']) + ' TND',
            'reste': tnd(max(doc['net_restant'], 0)) + ' TND',
            'client': doc['client_nom'] or '', 'jours_retard': max(retard, 0),
            'societe': get_societe()['raison_sociale'] or APP_NAME}


def modele_courriel(doc, genre='document'):
    """(objet, message) proposés pour l'envoi d'un document ou la relance d'un impayé."""
    soc, v = get_societe(), variables_courriel(doc)
    if genre == 'relance':
        objet = soc['relance_objet'] or courriel.RELANCE_OBJET_DEFAUT
        message = soc['relance_message'] or courriel.RELANCE_MESSAGE_DEFAUT
    else:
        objet = soc['email_objet'] or courriel.OBJET_DEFAUT
        message = soc['email_message'] or courriel.MESSAGE_DEFAUT
    if soc['email_signature'].strip():
        # La signature, ajoutée à l'envoi, remplace la ligne « {societe} » qui termine les modèles (ceux par défaut)
        message = re.sub(r'\n[ \t]*\{societe\}\s*$', '', message)
    return courriel.remplir(objet, v), courriel.remplir(message, v)


def note_signature():
    """Ce que l'envoi ajoute à la fin du message (dit sous le message, dans « Envoyer ») : '' s'il n'ajoute rien."""
    soc = get_societe()
    m = RE_LOGO.fullmatch(soc['logo_url'] or '')
    logo = soc['email_signature_logo'] and m is not None and m.group('ext') == 'png'
    if soc['email_signature'].strip():
        return 'Votre signature et le logo sont ajoutés à la fin.' if logo else 'Votre signature est ajoutée à la fin.'
    return 'Le logo est ajouté à la fin.' if logo else ''


# ─── PIÈCES JOINTES ───────────────────────────────────────────────────────────
def ajouter_pieces(doc_id, envoyes):
    """Enregistre les fichiers reçus. Renvoie (nombre ajouté, [messages d'erreur])."""
    ajoutes, erreurs = 0, []
    deja = one("SELECT COUNT(*) AS n FROM pieces WHERE document_id=%s", (doc_id,))['n']
    for fs in envoyes:
        if not fs or not fs.filename:
            continue
        if deja + ajoutes >= MAX_PIECES:
            erreurs.append(f'{MAX_PIECES} pièces jointes au maximum par document.')
            break
        data = fs.stream.read(MAX_PIECE + 1)
        if len(data) > MAX_PIECE:
            erreurs.append(f'« {fs.filename[:80]} » dépasse 10 Mo.')
            continue
        genre = fichiers.type_fichier(data[:16])
        if not genre:
            erreurs.append(f'« {fs.filename[:80]} » refusé : seuls les PDF et les images '
                           '(JPG, PNG, WEBP, GIF) sont acceptés.')
            continue
        ext, mime = genre
        q("""INSERT INTO pieces (document_id, nom, mime, taille, contenu, ajoute_par)
             VALUES (%s,%s,%s,%s,%s,%s)""",
          (doc_id, fichiers.nom_propre(fs.filename, ext), mime, len(data), data,
           g.user['username'] if g.get('user') else ''))
        ajoutes += 1
    return ajoutes, erreurs


@app.route('/documents/<int:did>/pieces', methods=['POST'])
def piece_ajouter(did):
    doc = load_doc(did)
    ajoutes, erreurs = ajouter_pieces(did, request.files.getlist('pieces'))
    for e in erreurs:
        flash(e, 'error')
    if ajoutes:
        flash(f"{ajoutes} pièce(s) jointe(s) à {DOC_TYPES[doc['type']]['label'].lower()} "
              f"{doc['numero']}.", 'success')
    elif not erreurs:
        flash('Aucun fichier choisi.', 'error')
    return go(f'/documents/{did}')


@app.route('/pieces/<int:pid>')
def piece_voir(pid):
    p = one("SELECT nom, mime, contenu FROM pieces WHERE id=%s", (pid,))
    if not p:
        abort(404)
    return send_file(io.BytesIO(bytes(p['contenu'])), mimetype=p['mime'], download_name=p['nom'],
                     as_attachment=request.args.get('dl') == '1')


@app.route('/pieces/<int:pid>/delete', methods=['POST'])
def piece_supprimer(pid):
    p = one("SELECT document_id, nom FROM pieces WHERE id=%s", (pid,))
    if not p:
        abort(404)
    q("DELETE FROM pieces WHERE id=%s", (pid,))
    flash(f"Pièce jointe « {p['nom']} » supprimée.", 'warning')
    return go(f"/documents/{p['document_id']}")


@app.route('/api/next-numero')
def api_next_numero():
    doc_type = doc_type_arg(request.args.get('type', 'facture'))
    if doc_type not in TYPES_AUTO:
        return jsonify({'numero': ''})
    exercice = to_exercice(request.args.get('exercice'), exercice_courant())
    return jsonify({'numero': next_numero(doc_type, exercice)[0]})
