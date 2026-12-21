"""État de TVA et exports pour le comptable (Excel ou CSV)."""
import io
from datetime import date

from flask import abort, render_template, send_file

import tableur
from app import DOC_TYPES, MODES_REGLEMENT, app, get_societe, journal, nb, one, rows
from vues_documents import DOC_SELECT, etat, mois_de_l_annee, periode_args, synthese
from vues_reglements import TRANCHES, impayes, retenues_periode

MIME_XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


# ─── TVA ──────────────────────────────────────────────────────────────────────
def _retenues_tva(du, au):
    """Retenues de TVA constatées sur la période, par sens (date du règlement)."""
    res = {'vente': 0.0, 'achat': 0.0}
    for r in rows("""SELECT d.type, SUM(r.montant) AS total
                     FROM reglements r JOIN documents d ON d.id = r.document_id
                     WHERE r.mode = 'retenue_tva' AND d.statut <> 'annule'
                       AND r.date_reglement BETWEEN %s AND %s GROUP BY d.type""", (du, au)):
        res[DOC_TYPES[r['type']]['sens']] += r['total']
    return {k: round(v, 3) for k, v in res.items()}


@app.route('/tva')
def tva():
    du, au = periode_args()
    syn = synthese(du, au)
    timbres = one("""SELECT COUNT(*) AS nb, COALESCE(SUM(timbre), 0) AS total FROM documents
                     WHERE type='facture' AND statut <> 'annule' AND timbre > 0
                       AND date_doc BETWEEN %s AND %s""", (du, au))
    journaux = {'vente': [], 'achat': []}
    for d in rows(DOC_SELECT + """ WHERE d.statut <> 'annule'
                                    AND d.type IN ('facture', 'avoir', 'achat', 'avoir_achat')
                                    AND d.date_doc BETWEEN %s AND %s
                                  ORDER BY d.date_doc, d.id""", (du, au)):
        dt = DOC_TYPES[d['type']]
        for k in ('total_ht', 'total_tva', 'total_ttc'):
            d[k] = round(dt['signe'] * d[k], 3)
        journaux[dt['sens']].append(d)
    return render_template('tva.html', du=du, au=au, syn=syn, timbres=timbres, journal=journaux,
                           retenues_tva=_retenues_tva(du, au),
                           mois=mois_de_l_annee(date.today().year), cabinet=get_societe())


# ─── FEUILLES D'EXPORT ────────────────────────────────────────────────────────
def feuille_journal(sens, du, au):
    """Journal des ventes ou des achats : une ligne par pièce, bases et TVA ventilées par taux."""
    types = [t for t, c in DOC_TYPES.items() if c['sens'] == sens and c['signe'] != 0]
    docs = rows(DOC_SELECT + """ WHERE d.statut <> 'annule' AND d.type = ANY(%s)
                                  AND d.date_doc BETWEEN %s AND %s
                                ORDER BY d.date_doc, d.id""", (types, du, au))
    par_doc = {}
    for r in rows("""SELECT l.document_id, l.tva AS taux, SUM(l.ht) AS base, SUM(l.mt_tva) AS tva
                     FROM v_lignes l JOIN documents d ON d.id = l.document_id
                     WHERE d.statut <> 'annule' AND d.type = ANY(%s) AND d.date_doc BETWEEN %s AND %s
                     GROUP BY l.document_id, l.tva""", (types, du, au)):
        par_doc.setdefault(r['document_id'], {})[r['taux']] = (r['base'], r['tva'])
    taux = sorted({t for v in par_doc.values() for t in v})
    entetes = (['Date', 'N° pièce', 'Type', 'Fournisseur' if sens == 'achat' else 'Client',
                'Matricule fiscal', 'Total HT']
               + [f'Base {nb(t)} %' for t in taux] + [f'TVA {nb(t)} %' for t in taux]
               + ['Total TVA', 'Timbre', 'Net TTC', 'Retenue à la source', 'Réglé', 'Reste dû', 'État'])
    lignes = []
    for d in docs:
        s = DOC_TYPES[d['type']]['signe']
        ventil = par_doc.get(d['id'], {})
        payable = s > 0
        lignes.append(
            [d['date_doc'], d['numero'], DOC_TYPES[d['type']]['label'], d['client_nom'] or '',
             d['client_mf'] or '', round(s * d['total_ht'], 3)]
            + [round(s * ventil.get(t, (0.0, 0.0))[0], 3) for t in taux]
            + [round(s * ventil.get(t, (0.0, 0.0))[1], 3) for t in taux]
            + [round(s * d['total_tva'], 3), round(s * d['timbre'], 3), round(s * d['total_net'], 3),
               round(d['rs_attendue'] + d['rs_tva_attendue'], 3) if payable else None,
               round(d['regle'], 3) if payable else None,
               round(d['reste'], 3) if payable else None, etat(d)[1]])
    total = None
    if lignes:
        total = ['Total', None, None, None, None]
        for col in range(5, len(entetes) - 1):
            vals = [l[col] for l in lignes if isinstance(l[col], float)]
            total.append(round(sum(vals), 3) if vals else None)
        total.append(None)
    return {'titre': 'Journal des achats' if sens == 'achat' else 'Journal des ventes',
            'entetes': entetes, 'lignes': lignes, 'total': total}


def feuille_tva(du, au):
    syn = synthese(du, au)
    lignes = []
    for sens, nom in (('vente', 'TVA collectée (ventes)'), ('achat', 'TVA déductible (achats)')):
        for t in syn[sens]['par_taux']:
            lignes.append([nom, f"{nb(t['taux'])} %", t['base'], t['tva']])
        lignes.append([f'Total {nom}', None, syn[sens]['ht'], syn[sens]['tva']])
    ret = _retenues_tva(du, au)
    if ret['vente']:
        lignes.append(['TVA retenue à la source par les clients', None, None, ret['vente']])
    if ret['achat']:
        lignes.append(['TVA retenue à la source sur les fournisseurs', None, None, ret['achat']])
    return {'titre': 'État de TVA', 'entetes': ['Rubrique', 'Taux', 'Base HT', 'TVA'],
            'lignes': lignes,
            'total': ['TVA à payer' if syn['solde'] >= 0 else 'Crédit de TVA', None, None,
                      abs(syn['solde'])]}


def feuille_reglements(du, au):
    lignes = []
    for r in rows("""SELECT r.date_reglement, r.montant, r.mode, r.reference, r.note,
                            d.type, d.numero, t.raison_sociale AS tiers_nom
                     FROM reglements r JOIN documents d ON d.id = r.document_id
                     LEFT JOIN tiers t ON t.id = d.tiers_id
                     WHERE d.statut <> 'annule' AND r.date_reglement BETWEEN %s AND %s
                     ORDER BY r.date_reglement, r.id""", (du, au)):
        achat = DOC_TYPES[r['type']]['sens'] == 'achat'
        lignes.append([r['date_reglement'], 'Décaissement' if achat else 'Encaissement',
                       r['tiers_nom'] or '', f"{DOC_TYPES[r['type']]['label']} {r['numero']}",
                       MODES_REGLEMENT.get(r['mode'], r['mode']), r['reference'], r['note'],
                       r['montant'] if not achat else None, r['montant'] if achat else None])
    total = ['Total', None, None, None, None, None, None,
             round(sum(l[7] or 0 for l in lignes), 3), round(sum(l[8] or 0 for l in lignes), 3)]
    return {'titre': 'Règlements',
            'entetes': ['Date', 'Sens', 'Tiers', 'Document', 'Mode', 'Référence', 'Note',
                        'Encaissé', 'Décaissé'],
            'lignes': lignes, 'total': total if lignes else None}


def feuille_retenues(du, au):
    res = retenues_periode(du, au)
    lignes = []
    for cle, nom in (('operees', 'Opérée sur fournisseur'), ('subies', 'Subie (client)')):
        for r in res[cle]:
            lignes.append([r['date_reglement'], nom,
                           'Retenue de TVA' if r['mode'] == 'retenue_tva' else 'Retenue à la source',
                           r['tiers_nom'] or '', r['tiers_mf'] or '',
                           f"{DOC_TYPES[r['type']]['label']} {r['numero']}", r['reference'],
                           r['brut'], r['taux'], r['montant']])
    return {'titre': 'Retenues à la source',
            'entetes': ['Date', 'Nature', 'Type', 'Tiers', 'Matricule fiscal', 'Document',
                        'N° certificat', 'Montant brut', 'Taux %', 'Retenue'],
            'lignes': lignes,
            'total': ['Total', None, None, None, None, None, None, None, None,
                      round(sum(l[9] for l in lignes), 3)] if lignes else None}


def feuille_echeancier(du=None, au=None):
    libelles = dict(TRANCHES)
    lignes = []
    for sens, nom in (('vente', 'Client'), ('achat', 'Fournisseur')):
        for d in impayes(sens):
            lignes.append([nom, d['client_nom'] or '', f"{DOC_TYPES[d['type']]['label']} {d['numero']}",
                           d['date_doc'], d['echeance_eff'], max(d['jours'], 0), libelles[d['tranche']],
                           round(d['total_net'], 3), round(d['regle'], 3), round(d['reste'], 3)])
    return {'titre': 'Échéancier',
            'entetes': ['Tiers', 'Nom', 'Document', 'Date', 'Échéance', 'Jours de retard',
                        'Ancienneté', 'Montant', 'Réglé', 'Reste dû'],
            'lignes': lignes,
            'total': ['Total', None, None, None, None, None, None,
                      round(sum(l[7] for l in lignes), 3), round(sum(l[8] for l in lignes), 3),
                      round(sum(l[9] for l in lignes), 3)] if lignes else None}


EXPORTS = {
    'ventes': ('Journal des ventes', lambda du, au: feuille_journal('vente', du, au)),
    'achats': ('Journal des achats', lambda du, au: feuille_journal('achat', du, au)),
    'tva': ('État de TVA', feuille_tva),
    'reglements': ('Règlements (encaissements et décaissements)', feuille_reglements),
    'retenues': ('Retenues à la source', feuille_retenues),
    'echeancier': ("Échéancier des impayés (à la date d'aujourd'hui)", feuille_echeancier),
}


@app.route('/exports')
def exports():
    du, au = periode_args()
    return render_template('exports.html', du=du, au=au, exports=EXPORTS,
                           mois=mois_de_l_annee(date.today().year))


@app.route('/exports/<nom>.<any(xlsx,csv):fmt>')
def export_fichier(nom, fmt):
    du, au = periode_args()
    if nom == 'tout' and fmt == 'xlsx':
        feuilles = [f(du, au) for _, f in EXPORTS.values()]
    elif nom in EXPORTS:
        feuilles = [EXPORTS[nom][1](du, au)]
    else:
        abort(404)
    data = tableur.classeur_xlsx(feuilles) if fmt == 'xlsx' else tableur.fichier_csv(feuilles[0])
    fichier = f'facturna-{nom}-{du:%Y%m%d}-{au:%Y%m%d}.{fmt}'
    journal('Export', fichier)                    # qui a sorti quelles données, et quand
    return send_file(io.BytesIO(data), mimetype=MIME_XLSX if fmt == 'xlsx' else 'text/csv',
                     as_attachment=True, download_name=fichier)
