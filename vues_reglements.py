"""Règlements, échéancier des impayés, relevés de compte et retenues à la source."""
import io
from datetime import date

from flask import abort, flash, render_template, request, send_file

import tableur
from app import (DOC_TYPES, MODES_REGLEMENT, MODES_RETENUE, TIERS_TYPES, app, exercice_courant,
                 get_societe, go, one, q, rows, tnd, to_date, to_num)
from montant_lettres import montant_en_lettres
from vues_documents import (DOC_SELECT, EPS, enregistrer_reglement, inserer_reglements, lignes_retenue, load_doc,
                            mois_de_l_annee, periode_args, retenue_manquante, sync_statut)


# ─── RÈGLEMENTS D'UN DOCUMENT ─────────────────────────────────────────────────
@app.route('/documents/<int:did>/reglements', methods=['POST'])
def reglement_ajouter(did):
    doc = load_doc(did)
    f = request.form
    ok, res = enregistrer_reglement(
        doc, to_num(f.get('montant'), 0), f.get('mode', ''),
        to_date(f.get('date_reglement')) or date.today(),
        f.get('reference', '').strip()[:60], f.get('note', '').strip()[:200],
        avec_retenue=bool(f.get('avec_retenue')))
    if not ok:
        flash(res, 'error')
        return go(f'/documents/{did}')
    apres = sync_statut(did)
    label = DOC_TYPES[doc['type']]['label'].lower()
    detail = ' + '.join(f"{tnd(mt)} TND ({MODES_REGLEMENT[m].lower()})" for m, mt in res)
    flash(f"Règlement enregistré sur {label} {doc['numero']} : {detail}."
          + (' Document soldé.' if apres['statut'] == 'paye' else
             f" Reste dû : {tnd(apres['reste'])} TND."), 'success')
    return go(f'/documents/{did}')


@app.route('/documents/<int:did>/constater-retenue', methods=['POST'])
def retenue_constater(did):
    """Document soldé sans sa retenue à la source (taux choisi après le règlement, ou case décochée au paiement).

    Le client a payé le net et retenu le reste : le dernier règlement assez grand est diminué du montant de la
    retenue, et la retenue est enregistrée à la même date. Le total réglé ne change pas, la retenue entre dans l'état.
    """
    doc = load_doc(did)
    rs, rs_tva = retenue_manquante(doc)
    total = round(rs + rs_tva, 3)
    if total <= EPS:
        flash('Aucune retenue à constater sur ce document.', 'warning')
        return go(f'/documents/{did}')
    r = one("""SELECT * FROM reglements WHERE document_id=%s AND mode NOT IN ('retenue', 'retenue_tva')
                 AND montant >= %s ORDER BY date_reglement DESC, id DESC LIMIT 1""", (did, total - EPS))
    if not r:
        flash("Aucun règlement assez grand pour en déduire la retenue : supprimez les règlements, puis ressaisissez-les "
              "en cochant « Constater aussi la retenue à la source ».", 'error')
        return go(f'/documents/{did}#reglements')
    reste_du_reglement = round(r['montant'] - total, 3)
    if reste_du_reglement > EPS:
        q("UPDATE reglements SET montant=%s WHERE id=%s", (reste_du_reglement, r['id']))
    else:
        q("DELETE FROM reglements WHERE id=%s", (r['id'],))     # il ne couvrait que la retenue
    inserer_reglements(doc, r['date_reglement'], lignes_retenue(doc, rs, rs_tva))
    sync_statut(did)
    mode = MODES_REGLEMENT.get(r['mode'], r['mode']).lower()
    flash(f"Retenue constatée sur {DOC_TYPES[doc['type']]['label'].lower()} {doc['numero']} : {tnd(total)} TND, "
          f"au {r['date_reglement'].strftime('%d/%m/%Y')}. Le règlement ({mode}) passe de {tnd(r['montant'])} à "
          f"{tnd(max(reste_du_reglement, 0))} TND ; la retenue figure désormais dans l'état des retenues.", 'success')
    return go(f'/documents/{did}#reglements')


@app.route('/reglements/<int:rid>/delete', methods=['POST'])
def reglement_supprimer(rid):
    r = one("SELECT * FROM reglements WHERE id=%s", (rid,))
    if not r:
        abort(404)
    doc = load_doc(r['document_id'])
    q("DELETE FROM reglements WHERE id=%s", (rid,))
    sync_statut(doc['id'])
    flash(f"Règlement de {tnd(r['montant'])} TND ({MODES_REGLEMENT.get(r['mode'], r['mode']).lower()}) "
          f"supprimé sur {DOC_TYPES[doc['type']]['label'].lower()} {doc['numero']}.", 'warning')
    return go(f"/documents/{doc['id']}")


@app.route('/reglements/<int:rid>/certificat')
def certificat_retenue(rid):
    """Certificat de retenue à remettre au fournisseur (nous sommes le payeur)."""
    r = one("SELECT * FROM reglements WHERE id=%s", (rid,))
    if not r or r['mode'] not in MODES_RETENUE:
        abort(404)
    doc = load_doc(r['document_id'])
    if DOC_TYPES[doc['type']]['sens'] != 'achat':
        abort(404)                # sur une vente, c'est le client qui établit le certificat
    tva = r['mode'] == 'retenue_tva'
    taux = doc['rs_tva_taux'] if tva else doc['rs_taux']
    brut = round(r['montant'] * 100 / taux, 3) if taux > 0 else None
    return render_template('certificat.html', r=r, doc=doc, tva=tva, taux=taux, brut=brut,
                           net=round(brut - r['montant'], 3) if brut is not None else None,
                           lettres=montant_en_lettres(r['montant']), cabinet=get_societe())


# ─── ÉCHÉANCIER : ce qui reste à encaisser ou à payer, par ancienneté ─────────
TRANCHES = [('non_echu', 'Non échu'), ('j30', '1 à 30 jours'), ('j60', '31 à 60 jours'),
            ('j90', '61 à 90 jours'), ('plus', 'Plus de 90 jours')]


def _tranche(jours):
    if jours <= 0:
        return 'non_echu'
    return 'j30' if jours <= 30 else 'j60' if jours <= 60 else 'j90' if jours <= 90 else 'plus'


def impayes(sens):
    """Documents non soldés d'un sens (vente / achat), du plus ancien au plus récent."""
    auj = date.today()
    docs = rows(DOC_SELECT + """ WHERE d.type=%s AND d.statut='en_cours' AND e.reste > 0.0005
                                 ORDER BY COALESCE(d.date_echeance, d.date_doc + s.delai_paiement), d.id""",
                ('achat' if sens == 'achat' else 'facture',))
    for d in docs:
        d['jours'] = (auj - d['echeance_eff']).days
        d['tranche'] = _tranche(d['jours'])
    return docs


@app.route('/echeancier')
def echeancier():
    sens = 'achat' if request.args.get('sens') == 'achat' else 'vente'
    docs = impayes(sens)
    totaux = {k: 0.0 for k, _ in TRANCHES}
    par_tiers = {}
    for d in docs:
        totaux[d['tranche']] += d['reste']
        t = par_tiers.setdefault(d['tiers_id'], {'id': d['tiers_id'], 'nom': d['client_nom'] or '—',
                                                 'nb': 0, 'reste': 0.0, 'retard': 0.0})
        t['nb'] += 1
        t['reste'] += d['reste']
        if d['jours'] > 0:
            t['retard'] += d['reste']
    total = round(sum(totaux.values()), 3)
    # Rien à encaisser : on dit pourquoi, pour que la page vide ne passe pas pour une panne — combien de factures
    # sont soldées, et combien l'ont été dès leur saisie (« Payé comptant »), cause fréquente de surprise.
    soldees = None if docs else one("""
        SELECT COUNT(*) AS n,
               COUNT(*) FILTER (WHERE EXISTS (SELECT 1 FROM reglements r WHERE r.document_id = d.id
                                              AND r.note = 'Payé comptant')) AS comptant
        FROM documents d WHERE d.type=%s AND d.statut='paye'""", ('achat' if sens == 'achat' else 'facture',))
    return render_template('echeancier.html', sens=sens, docs=docs, tranches=TRANCHES, soldees=soldees,
                           totaux={k: round(v, 3) for k, v in totaux.items()}, total=total,
                           en_retard=round(total - totaux['non_echu'], 3),
                           par_tiers=sorted(par_tiers.values(), key=lambda t: -t['reste']),
                           cabinet=get_societe())


# ─── RELEVÉ DE COMPTE D'UN CLIENT OU D'UN FOURNISSEUR ─────────────────────────
def mouvements_tiers(tiers_id, du, au):
    """Factures, avoirs et règlements d'un tiers. Renvoie (solde avant `du`, lignes de la période)."""
    lignes = rows("""
        SELECT d.date_doc AS jour, 0 AS ordre, d.id AS doc_id, d.type, d.numero,
               COALESCE(v.ttc, 0) + d.timbre AS montant, '' AS mode, '' AS reference
        FROM documents d LEFT JOIN v_totaux v ON v.document_id = d.id
        WHERE d.tiers_id = %s AND d.statut <> 'annule'
          AND d.type IN ('facture', 'avoir', 'achat', 'avoir_achat') AND d.date_doc <= %s
        UNION ALL
        SELECT r.date_reglement, 1, d.id, d.type, d.numero, r.montant, r.mode, r.reference
        FROM reglements r JOIN documents d ON d.id = r.document_id
        WHERE d.tiers_id = %s AND d.statut <> 'annule' AND r.date_reglement <= %s
        ORDER BY jour, ordre, doc_id""", (tiers_id, au, tiers_id, au))
    ouverture, solde, periode = 0.0, 0.0, []
    for l in lignes:
        if l['mode']:                                    # règlement ou retenue : diminue le solde
            l['libelle'] = f"{MODES_REGLEMENT.get(l['mode'], l['mode'])} — {DOC_TYPES[l['type']]['label'].lower()} {l['numero']}"
            l['debit'], l['credit'] = 0.0, l['montant']
        elif DOC_TYPES[l['type']]['signe'] < 0:          # avoir
            l['libelle'] = f"{DOC_TYPES[l['type']]['label']} {l['numero']}"
            l['debit'], l['credit'] = 0.0, l['montant']
        else:                                            # facture
            l['libelle'] = f"{DOC_TYPES[l['type']]['label']} {l['numero']}"
            l['debit'], l['credit'] = l['montant'], 0.0
        solde = round(solde + l['debit'] - l['credit'], 3)
        l['solde'] = solde
        if l['jour'] < du:
            ouverture = solde
        else:
            periode.append(l)
    return ouverture, periode


@app.route('/<any(clients,fournisseurs):kind>/<int:cid>/releve')
def tiers_releve(kind, cid):
    tt = TIERS_TYPES[kind]
    tiers = one("SELECT * FROM tiers WHERE id=%s AND type=%s", (cid, tt['type']))
    if not tiers:
        abort(404)
    annee = int(exercice_courant())
    du = to_date(request.args.get('du')) or date(annee, 1, 1)
    au = to_date(request.args.get('au')) or max(date.today(), du)
    if au < du:
        du, au = au, du
    ouverture, lignes = mouvements_tiers(cid, du, au)
    debit = round(sum(l['debit'] for l in lignes), 3)
    credit = round(sum(l['credit'] for l in lignes), 3)
    solde = round(ouverture + debit - credit, 3)
    fmt = request.args.get('format')
    if fmt in ('xlsx', 'csv'):
        feuille = {'titre': f"Relevé {tiers['raison_sociale']}",
                   'entetes': ['Date', 'Libellé', 'Référence', 'Débit', 'Crédit', 'Solde'],
                   'lignes': [[du, 'Solde antérieur', None, None, None, ouverture]]
                   + [[l['jour'], l['libelle'], l['reference'] or None, l['debit'] or None,
                       l['credit'] or None, l['solde']] for l in lignes],
                   'total': ['Total', None, None, debit, credit, solde]}
        data = tableur.classeur_xlsx([feuille]) if fmt == 'xlsx' else tableur.fichier_csv(feuille)
        return send_file(io.BytesIO(data), as_attachment=True,
                         mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
                         if fmt == 'xlsx' else 'text/csv',
                         download_name=f'releve-{cid}-{du:%Y%m%d}-{au:%Y%m%d}.{fmt}')
    return render_template('releve.html', tiers=tiers, kind=kind, tt=tt, du=du, au=au,
                           ouverture=ouverture, lignes=lignes, debit=debit, credit=credit,
                           solde=solde, cabinet=get_societe())


# ─── ÉTAT DES RETENUES À LA SOURCE ────────────────────────────────────────────
def retenues_periode(du, au):
    """Retenues constatées sur la période (date du règlement), séparées par sens.

    'operees' : retenues que nous avons faites sur nos fournisseurs, à reverser au Trésor.
    'subies'  : retenues que nos clients ont faites sur nous, à déduire de notre impôt.
    """
    res = {'operees': [], 'subies': []}
    for r in rows("""
            SELECT r.id, r.date_reglement, r.montant, r.mode, r.reference,
                   d.id AS doc_id, d.type, d.numero, d.date_doc, d.rs_taux, d.rs_tva_taux,
                   t.raison_sociale AS tiers_nom, t.matricule_fiscal AS tiers_mf
            FROM reglements r JOIN documents d ON d.id = r.document_id
            LEFT JOIN tiers t ON t.id = d.tiers_id
            WHERE r.mode IN ('retenue', 'retenue_tva') AND d.statut <> 'annule'
              AND r.date_reglement BETWEEN %s AND %s
            ORDER BY r.date_reglement, r.id""", (du, au)):
        r['taux'] = r['rs_tva_taux'] if r['mode'] == 'retenue_tva' else r['rs_taux']
        r['brut'] = round(r['montant'] * 100 / r['taux'], 3) if r['taux'] > 0 else None
        res['operees' if DOC_TYPES[r['type']]['sens'] == 'achat' else 'subies'].append(r)
    return res


def retenues_a_constater(du, au):
    """Documents datés de la période dont la retenue prévue n'est pas (ou pas entièrement) constatée.

    Ils ne comptent pas dans l'état — une retenue n'existe qu'une fois opérée, au paiement —, mais sont montrés à
    part pour qu'aucune ne soit oubliée : soit elle suivra le prochain règlement (document non soldé), soit le
    document a été soldé sans elle et il faut la constater depuis sa fiche.
    """
    out = []
    for d in rows(DOC_SELECT + """ WHERE d.type IN ('facture', 'achat') AND d.statut <> 'annule'
                                     AND d.date_doc BETWEEN %s AND %s ORDER BY d.date_doc, d.id""", (du, au)):
        prevue = round(d['rs_attendue'] + d['rs_tva_attendue'], 3)
        faite = round(d['rs_faite'] + d['rs_tva_faite'], 3)
        if prevue - faite > EPS:
            d.update(prevue=prevue, faite=faite, manque=round(prevue - faite, 3), soldee=d['reste'] <= EPS,
                     operee=DOC_TYPES[d['type']]['sens'] == 'achat')
            out.append(d)
    return out


def _totaux_retenues(lignes):
    return {m: round(sum(l['montant'] for l in lignes if l['mode'] == m), 3) for m in MODES_RETENUE}


@app.route('/retenues')
def retenues():
    du, au = periode_args()
    res = retenues_periode(du, au)
    return render_template('retenues.html', du=du, au=au, res=res, a_constater=retenues_a_constater(du, au),
                           totaux={k: _totaux_retenues(v) for k, v in res.items()},
                           mois=mois_de_l_annee(date.today().year), cabinet=get_societe())
