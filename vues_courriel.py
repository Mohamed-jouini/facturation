"""Envoi des documents par e-mail (PDF joint) et relances des factures impayées."""
from datetime import date

from flask import flash, g, request

import courriel
import pdf
from app import (APP_NAME, DOC_TYPES, TYPES_AUTO, app, config_smtp, db, get_societe, go, journal, logo_courriel,
                 one, q, rows)
from vues_documents import DOC_SELECT, EPS, load_doc, modele_courriel, nom_pdf, pdf_document


def _auteur():
    return g.user['username'] if g.get('user') else 'automate'


def signature():
    """Signature ajoutée à la fin de chaque e-mail (Paramètres → E-mail) : ses lignes, avec leur mise en forme, le
    logo de la société s'il est demandé, et sa place (à gauche du texte ou dessous)."""
    soc = get_societe()
    lignes = courriel.signature_enregistree(soc['email_signature_html'], soc['email_signature'])
    return {'lignes': courriel.remplir_signature(lignes, {'societe': soc['raison_sociale'] or APP_NAME}),
            'logo': logo_courriel() if soc['email_signature_logo'] else None,
            'position': soc['email_signature_position']}


def _noter(doc_id, genre, destinataires, objet, erreur=''):
    q("""INSERT INTO envois (document_id, genre, destinataire, objet, ok, erreur, envoye_par)
         VALUES (%s,%s,%s,%s,%s,%s,%s)""",
      (doc_id, genre, ', '.join(destinataires)[:300], objet[:200], not erreur, erreur[:300], _auteur()))


def envoyer_document(doc, genre='document', destinataires=None, objet=None, message=None, copie=False):
    """Envoie le PDF du document. Renvoie (True, destinataires) ou (False, message d'erreur).

    Chaque tentative, réussie ou non, est notée dans l'historique des envois du document.
    """
    soc = get_societe()
    try:
        a = destinataires if destinataires is not None else courriel.adresses(doc['client_email'])
    except ValueError as e:
        return False, str(e)
    if not a:
        return False, "Aucune adresse e-mail pour ce destinataire."
    if not soc['smtp_host']:
        # Rien n'est tenté : inutile de fabriquer le PDF ni de noter un échec
        return False, "L'envoi d'e-mails n'est pas configuré (Paramètres → E-mail)."
    defaut_objet, defaut_message = modele_courriel(doc, genre)
    objet = (objet or defaut_objet).strip()
    message = (message or defaut_message).strip()
    cci = [soc['email_copie']] if copie and soc['email_copie'] else []
    try:
        fichier = pdf_document(doc)
        courriel.envoyer(config_smtp(), a, objet, message,
                         pieces=[(nom_pdf(doc), fichier, 'application/pdf')], cci=cci, signature=signature())
    except pdf.PdfIndisponible as e:
        erreur = f'PDF indisponible : {e}'
    except courriel.CourrielErreur as e:
        erreur = str(e)
    else:
        _noter(doc['id'], genre, a, objet)
        journal('E-mail', f"{'Relance' if genre == 'relance' else 'Envoi'} de "
                          f"{DOC_TYPES[doc['type']]['label'].lower()} {doc['numero']} à {', '.join(a)}")
        return True, a
    _noter(doc['id'], genre, a, objet, erreur)
    return False, erreur


@app.route('/documents/<int:did>/envoyer', methods=['POST'])
def document_envoyer(did):
    doc = load_doc(did)
    if doc['type'] not in TYPES_AUTO:
        flash("Ce document n'est pas émis par nous : il ne s'envoie pas.", 'error')
        return go(f'/documents/{did}')
    f = request.form
    try:
        a = courriel.adresses(f.get('a', ''))
    except ValueError as e:
        flash(str(e), 'error')
        return go(f'/documents/{did}')
    ok, res = envoyer_document(doc, 'document', a, f.get('objet', '')[:200], f.get('message', '')[:4000],
                               copie=bool(f.get('copie')))
    label = DOC_TYPES[doc['type']]['label']
    if ok:
        flash(f"{label} {doc['numero']} envoyé par e-mail à {', '.join(res)}.", 'success')
    else:
        flash(f"{label} {doc['numero']} non envoyé : {res}", 'error')
    return go(f'/documents/{did}')


@app.route('/documents/<int:did>/relancer', methods=['POST'])
def document_relancer(did):
    """Relance immédiate d'une facture impayée, à la demande."""
    doc = load_doc(did)
    if doc['type'] != 'facture' or doc['statut'] != 'en_cours' or doc['net_restant'] <= EPS:
        flash("Seule une facture client non soldée peut être relancée.", 'error')
        return go(f'/documents/{did}')
    ok, res = envoyer_document(doc, 'relance', copie=True)
    if ok:
        flash(f"Relance de la facture {doc['numero']} envoyée à {', '.join(res)}.", 'success')
    else:
        flash(f"Relance de la facture {doc['numero']} non envoyée : {res}", 'error')
    return go(f'/documents/{did}')


# ─── RELANCES AUTOMATIQUES ────────────────────────────────────────────────────
LOT_ECRAN = 12     # relances envoyées par clic sur « Lancer les relances »


def executer_relances(aujourdhui=None, limite=None):
    """Relance les factures clients en retard selon les réglages (Paramètres → E-mail).

    Une facture est relancée si : elle n'est pas soldée, son échéance est dépassée depuis au moins
    `relance_delai` jours, le client a une adresse et n'a pas refusé les relances, le nombre maximal
    n'est pas atteint et la dernière relance date d'au moins `relance_intervalle` jours.
    Renvoie un bilan : {'actif', 'envoyees', 'erreurs', 'ignorees', 'message'}.
    """
    soc = get_societe()
    bilan = {'actif': bool(soc['relance_active']), 'envoyees': 0, 'erreurs': 0, 'ignorees': 0,
             'restantes': 0, 'message': ''}
    if not soc['relance_active']:
        bilan['message'] = 'Les relances automatiques sont désactivées.'
        return bilan
    if not soc['smtp_host']:
        bilan['message'] = "L'envoi d'e-mails n'est pas configuré."
        return bilan
    # Une seule passe à la fois (service automatique et bouton manuel ne se doublent pas).
    # Verrou de session : il survit aux validations faites après chaque envoi.
    # Un verrou par société : la passe de l'une n'empêche pas celle de l'autre.
    if not one("SELECT pg_try_advisory_lock(871236, %s) AS ok", (g.espace['id'],))['ok']:
        bilan['message'] = 'Une passe de relances est déjà en cours.'
        return bilan
    try:
        auj = aujourdhui or date.today()
        candidats = rows(DOC_SELECT + """
            WHERE d.type = 'facture' AND d.statut = 'en_cours'
              AND (e.reste - f.rs_restante - h.rs_tva_restante) > 0.0005
              AND COALESCE(t.email, '') <> '' AND NOT COALESCE(t.sans_relance, FALSE)
              AND COALESCE(d.date_echeance, d.date_doc + s.delai_paiement) + s.relance_delai <= %s
            ORDER BY COALESCE(d.date_echeance, d.date_doc + s.delai_paiement), d.id""", (auj,))
        deja = {r['document_id']: r for r in rows(
            """SELECT document_id, COUNT(*) AS n, MAX(created_at) AS dernier
               FROM envois WHERE genre = 'relance' AND ok GROUP BY document_id""")}
        a_faire = []
        for doc in candidats:
            h = deja.get(doc['id'])
            if h and (h['n'] >= soc['relance_max']
                      or (auj - h['dernier'].astimezone().date()).days < soc['relance_intervalle']):
                bilan['ignorees'] += 1
            else:
                a_faire.append(doc)
        echecs_suite = 0
        for i, doc in enumerate(a_faire):
            if limite is not None and bilan['envoyees'] + bilan['erreurs'] >= limite:
                bilan['restantes'] = len(a_faire) - i
                break
            ok, _ = envoyer_document(doc, 'relance', copie=True)
            # Chaque envoi est enregistré aussitôt : une passe interrompue ne relance jamais deux fois
            db().commit()
            if ok:
                bilan['envoyees'] += 1
                echecs_suite = 0
            else:
                bilan['erreurs'] += 1
                echecs_suite += 1
                if echecs_suite >= 3:           # serveur d'envoi en panne : inutile d'insister
                    bilan['message'] = "Arrêt après 3 échecs consécutifs : vérifiez le serveur d'envoi."
                    break
        if not bilan['message']:
            bilan['message'] = (
                f"{bilan['envoyees']} relance(s) envoyée(s), {bilan['erreurs']} échec(s), "
                f"{bilan['ignorees']} facture(s) déjà relancée(s) récemment ou au maximum."
                + (f" Il en reste {bilan['restantes']} : relancez l'opération." if bilan['restantes'] else ''))
        journal('Relances', bilan['message'])
    finally:
        try:
            q("SELECT pg_advisory_unlock(871236, %s)", (g.espace['id'],))
        except Exception:        # connexion en erreur : le verrou tombe de toute façon avec elle
            pass
    return bilan


@app.route('/relances/executer', methods=['POST'])
def relances_executer():
    # Par lots depuis l'écran, pour rester dans le délai de réponse du serveur web
    bilan = executer_relances(limite=LOT_ECRAN)
    flash('Relances : ' + bilan['message'], 'success' if bilan['actif'] and not bilan['erreurs'] else 'warning')
    return go('/echeancier')


@app.route('/parametres/email-test', methods=['POST'])
def email_test():
    """Envoie un message d'essai avec les réglages enregistrés (la page Paramètres enregistre puis essaie d'un seul
    bouton, par /parametres/email : voir vues_base.parametres_email)."""
    envoyer_essai(request.form.get('a', ''))
    return go('/parametres#email')


def envoyer_essai(texte_adresse):
    """Message d'essai à l'adresse indiquée, avec les réglages enregistrés ; le résultat est affiché en message."""
    try:
        a = courriel.adresses(texte_adresse, maxi=1)
        if not a:
            raise ValueError("Indiquez l'adresse qui doit recevoir l'essai.")
    except ValueError as e:
        flash(str(e), 'error')
        return
    soc = get_societe()
    objet = f"Essai d'envoi — {soc['raison_sociale'] or 'Facturna'}"
    try:
        courriel.envoyer(config_smtp(), a, objet,
                         "Ce message confirme que l'envoi d'e-mails depuis Facturna fonctionne.", signature=signature())
    except courriel.CourrielErreur as e:
        _noter(None, 'test', a, objet, str(e))
        flash(f"Essai non envoyé : {e}", 'error')
    else:
        _noter(None, 'test', a, objet)
        flash(f"Message d'essai envoyé à {a[0]}.", 'success')
