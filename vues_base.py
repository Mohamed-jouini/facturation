"""Tableau de bord, paramètres, clients et fournisseurs, catalogue d'articles, exercices."""
import io
import os
import re
from calendar import monthrange
from datetime import date

from flask import abort, flash, g, jsonify, render_template, request, send_file, send_from_directory
from markupsafe import Markup

import courriel
import fichiers
from app import (APP_NAME, BASE_PATH, DOC_TYPES, NUM_FORMATS, RE_LOGO, TIERS_TYPES, adresse_logo, app, dossier_logos,
                 exercice_courant, get_societe, get_tva_options, go, journal, logo_courriel, logo_pret,
                 noter_suppression, one, preparer_fichier_logo, q, refus_saisie, rows, saisie_gardee, taille_png,
                 to_date, to_num)
from vues_documents import DOC_SELECT, synthese

COULEURS_ANNEAU = ['#3A4030', '#B8935A', '#D6BE94', '#8A8F74', '#E6DCC6']


# ─── TABLEAU DE BORD ──────────────────────────────────────────────────────────
def _non_soldes(doc_type):
    """Nombre de documents non soldés et argent restant à encaisser (ou à verser)."""
    return one("SELECT COUNT(*) AS nb, COALESCE(SUM(x.net_restant), 0) AS total FROM ("
               + DOC_SELECT + " WHERE d.type=%s AND d.statut='en_cours') x WHERE x.reste > 0.0005",
               (doc_type,))


def _prochaines_echeances(doc_type):
    return rows(DOC_SELECT + """ WHERE d.type=%s AND d.statut='en_cours' AND e.reste > 0.0005
                                 ORDER BY COALESCE(d.date_echeance, d.date_doc + s.delai_paiement), d.id
                                 LIMIT 5""", (doc_type,))


@app.route('/')
def index():
    ex = exercice_courant()
    annee = int(ex)
    du, au = date(annee, 1, 1), date(annee, 12, 31)
    syn = synthese(du, au)
    docs_recents = rows(DOC_SELECT + " ORDER BY d.created_at DESC, d.id DESC LIMIT 8")

    # Ventes et achats HT par mois (avoirs déduits)
    mois = [{'vente': 0.0, 'achat': 0.0} for _ in range(12)]
    for r in rows("""SELECT EXTRACT(MONTH FROM d.date_doc)::int AS m, d.type, SUM(l.ht) AS ht
                     FROM v_lignes l JOIN documents d ON d.id = l.document_id
                     WHERE d.statut <> 'annule' AND d.type IN ('facture', 'avoir', 'achat', 'avoir_achat')
                       AND d.date_doc BETWEEN %s AND %s
                     GROUP BY 1, 2""", (du, au)):
        dt = DOC_TYPES[r['type']]
        mois[r['m'] - 1][dt['sens']] += dt['signe'] * r['ht']
    maxi = max([max(m['vente'], m['achat']) for m in mois] + [0])
    for m in mois:
        m['pv'] = round(100 * max(m['vente'], 0) / maxi, 1) if maxi else 0
        m['pa'] = round(100 * max(m['achat'], 0) / maxi, 1) if maxi else 0

    # Répartition des ventes par client : 4 premiers + « Autres » (anneau)
    par_client = [r for r in rows("""
        SELECT COALESCE(t.raison_sociale, 'Sans client') AS nom,
               SUM(CASE WHEN d.type = 'avoir' THEN -l.ht ELSE l.ht END) AS ht
        FROM v_lignes l JOIN documents d ON d.id = l.document_id
        LEFT JOIN tiers t ON t.id = d.tiers_id
        WHERE d.statut <> 'annule' AND d.type IN ('facture', 'avoir') AND d.date_doc BETWEEN %s AND %s
        GROUP BY t.id, t.raison_sociale ORDER BY 2 DESC""", (du, au)) if r['ht'] > 0]
    parts = par_client[:4]
    if len(par_client) > 4:
        parts.append({'nom': 'Autres', 'ht': sum(r['ht'] for r in par_client[4:])})
    total_parts, cumul = sum(r['ht'] for r in parts), 0.0
    for i, r in enumerate(parts):
        r['pct'] = round(100 * r['ht'] / total_parts, 1)
        r['debut'], r['couleur'] = round(cumul, 1), COULEURS_ANNEAU[i]
        cumul += r['pct']

    auj = date.today()
    tva_mois = synthese(auj.replace(day=1), auj.replace(day=monthrange(auj.year, auj.month)[1]))
    return render_template('index.html', syn=syn, exercice=ex, impayes=_non_soldes('facture'),
                           a_payer=_non_soldes('achat'), docs_recents=docs_recents,
                           cabinet=get_societe(), mois=mois, parts=parts,
                           total_parts=round(total_parts, 3), tva_mois=tva_mois,
                           a_encaisser=_prochaines_echeances('facture'),
                           a_regler=_prochaines_echeances('achat'), auj=auj)


# ─── PARAMÈTRES ───────────────────────────────────────────────────────────────
def _prefixe(f, nom, defaut):
    return re.sub(r'[^A-Za-z0-9]', '', f.get(nom, ''))[:8] or defaut


def _liste_taux_saisie(texte, defaut):
    """« 0, 7 ; 13,19 » → « 0,7,13,19 » ; les valeurs invalides sont écartées."""
    vals = [t.strip() for t in (texte or '').replace(';', ',').split(',')]
    vals = [t for t in vals if re.fullmatch(r'\d{1,2}(\.\d{1,2})?', t)]
    return ','.join(vals) or defaut


@app.route('/parametres', methods=['GET', 'POST'])
def parametres():
    if request.method == 'POST':
        f = request.form
        fmt = f.get('num_format', '')
        if fmt not in dict(NUM_FORMATS):
            fmt = NUM_FORMATS[0][0]
        ex = f.get('exercice_courant', '').strip()
        if not re.fullmatch(r'\d{4}', ex):
            ex = ''
        # Logo : uniquement notre propre fichier importé ou une adresse https
        logo_url = f.get('logo_url', '').strip()[:500]
        if not (RE_LOGO.fullmatch(logo_url) or re.fullmatch(r'https://[^\s"\'<>]+', logo_url)):
            logo_url = ''
        q("""UPDATE societe SET raison_sociale=%s, matricule_fiscal=%s, adresse=%s, tel=%s,
                 email=%s, rib=%s, timbre=%s, mention_legale=%s, logo_url=%s,
                 prefix_devis=%s, prefix_commande=%s, prefix_livraison=%s, prefix_facture=%s,
                 prefix_avoir=%s, prefix_commande_achat=%s, num_format=%s,
                 tva_rates=%s, exercice_courant=%s, rs_rates=%s, rs_base_timbre=%s, delai_paiement=%s
             WHERE id=1""",
          (f.get('raison_sociale', '').strip(), f.get('matricule_fiscal', '').strip(),
           f.get('adresse', '').strip(), f.get('tel', '').strip(), f.get('email', '').strip(),
           f.get('rib', '').strip(), to_num(f.get('timbre'), 1.0, lo=0),
           f.get('mention_legale', '').strip(), logo_url,
           _prefixe(f, 'prefix_devis', 'DEV'), _prefixe(f, 'prefix_commande', 'BC'),
           _prefixe(f, 'prefix_livraison', 'BL'), _prefixe(f, 'prefix_facture', 'FA'),
           _prefixe(f, 'prefix_avoir', 'AV'), _prefixe(f, 'prefix_commande_achat', 'BCF'), fmt,
           _liste_taux_saisie(f.get('tva_rates'), '0,7,13,19'), ex,
           _liste_taux_saisie(f.get('rs_rates'), '0.5,1,1.5,3,5,10,15'),
           bool(f.get('rs_base_timbre')), int(to_num(f.get('delai_paiement'), 30, lo=0, hi=365))))
        q("UPDATE exercices SET actif = (annee = %s)", (ex,))
        flash('Paramètres enregistrés.', 'success')
        return go('/parametres')
    societe = get_societe()
    m = RE_LOGO.fullmatch(societe['logo_url'] or '')
    signature = courriel.signature_enregistree(societe['email_signature_html'], societe['email_signature'])
    position = societe['email_signature_position'] if societe['email_signature_logo'] else 'sans'
    return render_template('parametres.html', cabinet=societe, NUM_FORMATS=NUM_FORMATS,
                           logo_pret=logo_pret(societe['logo_url']),
                           # Logo repris dans les e-mails : importé en PNG (« v=… » de son adresse, pour recharger l'aperçu)
                           logo_email_v=societe['logo_url'].partition('?')[2] or '1' if m and m.group('ext') == 'png' else '',
                           # Signature : écrite par courriel.py de bout en bout (texte échappé), d'où « Markup »
                           signature_zone=Markup(courriel.signature_html(signature)), signature_position=position,
                           signature_apercu=Markup(apercu_signature(signature, position)),
                           SECURITES=courriel.SECURITES, modeles={
                               'email_objet': courriel.OBJET_DEFAUT,
                               'email_message': courriel.MESSAGE_DEFAUT,
                               'relance_objet': courriel.RELANCE_OBJET_DEFAUT,
                               'relance_message': courriel.RELANCE_MESSAGE_DEFAUT},
                           variables=courriel.VARIABLES)


def _adresse_ou_vide(texte):
    """Une adresse e-mail valide, ou '' si le champ est vide. ValueError si elle est invalide."""
    liste = courriel.adresses(texte, maxi=1)
    return liste[0] if liste else ''


def apercu_signature(lignes, position):
    """Fin des e-mails telle qu'elle partira, pour la page Paramètres : fabriquée comme à l'envoi
    (courriel.bloc_signature), le logo étant montré par son adresse sur le site au lieu d'être joint au message.
    position : 'gauche' ou 'dessous' ; toute autre valeur : sans logo."""
    soc = get_societe()
    nom = soc['raison_sociale'] or APP_NAME
    logo = logo_courriel() if position in courriel.POSITIONS else None
    if logo:
        logo = (f"{BASE_PATH}/logo/logo-courriel.png?{soc['logo_url'].partition('?')[2] or '1'}", logo[1], logo[2])
    return courriel.bloc_signature(courriel.remplir_signature(lignes, {'societe': nom}), logo, position, nom)


@app.route('/parametres/signature', methods=['POST'])
def parametres_signature():
    """Signature en cours de saisie (rien n'est enregistré) : sa version mise au propre — ce que devient un collage
    dans la zone de saisie — et l'aperçu de la fin des e-mails."""
    lignes, images = courriel.lire_signature(request.form.get('html', ''))
    return jsonify({'html': courriel.signature_html(lignes), 'images': images,
                    'apercu': apercu_signature(lignes, request.form.get('position', ''))})


@app.route('/parametres/email', methods=['POST'])
def parametres_email():
    """Réglages d'envoi des e-mails et des relances (le mot de passe n'est jamais réaffiché)."""
    f = request.form
    hote = f.get('smtp_host', '').strip()[:253]
    securite = f.get('smtp_securite', 'starttls')
    try:
        if hote and not re.fullmatch(r'[A-Za-z0-9.\-]+', hote):
            raise ValueError("Adresse du serveur d'envoi invalide.")
        if securite not in courriel.SECURITES:
            raise ValueError('Mode de sécurité inconnu.')
        expediteur = _adresse_ou_vide(f.get('email_expediteur'))
        copie = _adresse_ou_vide(f.get('email_copie'))
    except ValueError as e:
        flash(str(e), 'error')
        return go('/parametres#email')
    q("""UPDATE societe SET smtp_host=%s, smtp_port=%s, smtp_securite=%s, smtp_user=%s,
             email_expediteur=%s, email_copie=%s, email_objet=%s, email_message=%s,
             relance_active=%s, relance_delai=%s, relance_intervalle=%s, relance_max=%s,
             relance_objet=%s, relance_message=%s WHERE id=1""",
      (hote, int(to_num(f.get('smtp_port'), 587, lo=1, hi=65535)), securite,
       f.get('smtp_user', '').strip()[:200], expediteur, copie,
       f.get('email_objet', '').strip()[:200], f.get('email_message', '').strip()[:4000],
       bool(f.get('relance_active')), int(to_num(f.get('relance_delai'), 7, lo=0, hi=365)),
       int(to_num(f.get('relance_intervalle'), 15, lo=1, hi=365)),
       int(to_num(f.get('relance_max'), 3, lo=1, hi=20)),
       f.get('relance_objet', '').strip()[:200], f.get('relance_message', '').strip()[:4000]))
    # Signature : relue et réécrite (courriel.lire_signature), jamais gardée telle qu'elle arrive. La zone de saisie
    # l'ajoute au formulaire à l'envoi ; si elle manque (script de la page en panne), celle en place est gardée.
    if 'email_signature_html' in f or 'email_signature' in f:
        lignes = (courriel.lire_signature(f.get('email_signature_html'))[0] if 'email_signature_html' in f
                  else courriel.lignes_texte(f.get('email_signature')))
        q("UPDATE societe SET email_signature=%s, email_signature_html=%s WHERE id=1",
          (courriel.signature_texte(lignes), courriel.signature_html(lignes) if courriel.mise_en_forme(lignes) else ''))
    position = f.get('email_signature_position')
    if position in courriel.POSITIONS:                    # logo à gauche du texte, ou dessous
        q("UPDATE societe SET email_signature_logo=TRUE, email_signature_position=%s WHERE id=1", (position,))
    elif position is not None:                            # « Pas de logo » : la place choisie avant est gardée
        q("UPDATE societe SET email_signature_logo=FALSE WHERE id=1")
    # Mot de passe : remplacé seulement s'il est saisi, effacé si la case est cochée
    if f.get('smtp_password_effacer'):
        q("UPDATE societe SET smtp_password='' WHERE id=1")
    elif f.get('smtp_password'):
        q("UPDATE societe SET smtp_password=%s WHERE id=1", (f.get('smtp_password')[:500],))
    flash("Réglages d'envoi des e-mails enregistrés.", 'success')
    if f.get('essai'):
        # « Enregistrer et envoyer un essai » : l'essai part avec ce qui vient d'être saisi, mot de passe compris
        # (autrefois un formulaire à part n'essayait que les réglages déjà enregistrés, et un mot de passe tapé
        # sans avoir d'abord cliqué « Enregistrer » était ignoré sans prévenir).
        from vues_courriel import envoyer_essai
        g.pop('societe', None)                   # les paramètres relus après l'enregistrement ci-dessus
        g.pop('smtp_secret', None)
        envoyer_essai(f.get('essai_a', ''))
    return go('/parametres#email')


@app.route('/upload-logo', methods=['POST'])
def upload_logo():
    f = request.files.get('logo_file')
    if not f or not f.filename:
        return jsonify({'error': 'Aucun fichier'}), 400
    ext = fichiers.type_image(f.stream.read(12))
    f.stream.seek(0)
    if not ext:
        return jsonify({'error': "Ce fichier n'est pas une image PNG, JPG, GIF ou WEBP"}), 400
    dossier = dossier_logos()                 # un dossier par société
    os.makedirs(dossier, exist_ok=True)
    for ancien in ('logo-origine.png', 'logo-courriel.png'):       # tirés du logo précédent
        try:
            os.remove(os.path.join(dossier, ancien))
        except FileNotFoundError:
            pass
    fname = f'logo.{ext}'
    f.save(os.path.join(dossier, fname))
    # La page Paramètres envoie une image déjà préparée (recadrée, passée en clair au besoin) et le dit.
    # Un envoi brut est préparé ici quand c'est possible (fichier PNG) ; sinon le logo reste tel quel.
    pret = request.form.get('prepare') == '1' or preparer_fichier_logo(dossier, fname)
    # Elle y joint la version de la signature des e-mails (fond blanc, 400 × 120 au plus) ; sans elle, cette version
    # sera fabriquée au premier envoi (app.logo_courriel)
    courriel_png = request.files.get('logo_courriel')
    if pret and ext == 'png' and courriel_png:
        donnees = courriel_png.stream.read(2_000_000)
        taille = taille_png(donnees)
        if taille and taille[0] <= 400 and taille[1] <= 120:
            chemin = os.path.join(dossier, 'logo-courriel.png')
            with open(chemin + '.tmp', 'wb') as sortie:          # mis en place d'un coup : jamais lu à moitié écrit
                sortie.write(donnees)
            os.replace(chemin + '.tmp', chemin)
    logo_url = adresse_logo(fname, pret)
    q("UPDATE societe SET logo_url=%s WHERE id=1", (logo_url,))
    journal('Modification', 'Logo remplacé')
    return jsonify({'ok': True, 'url': logo_url})


@app.route('/logo/<filename>')
def serve_logo(filename):
    if filename == 'logo-courriel.png':       # logo des e-mails : aperçu de la signature (Paramètres → E-mail)
        res = logo_courriel()
        if not res:
            abort(404)
        return send_file(io.BytesIO(res[0]), mimetype='image/png')
    if not re.fullmatch(r'logo\.(png|jpg|gif|webp)', filename):
        abort(404)
    return send_from_directory(dossier_logos(), filename)


# ─── CLIENTS ET FOURNISSEURS ──────────────────────────────────────────────────
@app.route('/<any(clients,fournisseurs):kind>')
def tiers_liste(kind):
    tt = TIERS_TYPES[kind]
    # Solde = factures - avoirs - règlements (documents annulés exclus)
    data = rows("""
        SELECT t.*, COUNT(d.id) AS nb_docs,
               COALESCE(SUM(CASE WHEN d.statut = 'annule' THEN 0
                                 WHEN d.type IN ('facture', 'achat') THEN COALESCE(v.ttc, 0) + d.timbre
                                 WHEN d.type IN ('avoir', 'avoir_achat') THEN -(COALESCE(v.ttc, 0) + d.timbre)
                                 ELSE 0 END), 0)
               - COALESCE((SELECT SUM(r.montant) FROM reglements r
                           JOIN documents d2 ON d2.id = r.document_id
                           WHERE d2.tiers_id = t.id AND d2.statut <> 'annule'), 0) AS solde
        FROM tiers t
        LEFT JOIN documents d ON d.tiers_id = t.id
        LEFT JOIN v_totaux v ON v.document_id = d.id
        WHERE t.type=%s GROUP BY t.id ORDER BY t.raison_sociale""", (tt['type'],))
    return render_template('clients.html', clients=data, kind=kind, tt=tt,
                           total=round(sum(c['solde'] for c in data), 3))


def _tiers_valeurs(f):
    return (f.get('raison_sociale', '').strip(), f.get('matricule_fiscal', '').strip(),
            f.get('adresse', '').strip(), f.get('tel', '').strip(),
            f.get('email', '').strip(), f.get('notes', '').strip(),
            round(to_num(f.get('rs_taux'), 0, lo=0, hi=100), 2), bool(f.get('sans_relance')))


def _tiers_erreur(vals):
    if not vals[0]:
        return 'La raison sociale est obligatoire.'
    if vals[4]:
        try:
            courriel.adresses(vals[4], maxi=3)
        except ValueError as e:
            return str(e)
    return None


CHAMPS_TIERS = ('raison_sociale', 'matricule_fiscal', 'adresse', 'tel', 'email', 'notes', 'rs_taux', 'sans_relance')


def _tiers_formulaire(kind, tt, client):
    """Formulaire d'un client ou d'un fournisseur. Ses valeurs : celles de la fiche (vides pour une création), ou
    celles d'une saisie refusée juste avant, rendues telles qu'elles ont été tapées (app.refus_saisie)."""
    v = dict(zip(CHAMPS_TIERS, ('', '', '', '', '', '', 0, False)))
    if client:
        v.update({champ: client[champ] for champ in CHAMPS_TIERS})
    saisie = saisie_gardee()
    if saisie:
        v.update(zip(CHAMPS_TIERS, _tiers_valeurs(saisie)))
    return render_template('client_form.html', client=client, v=v, kind=kind, tt=tt)


@app.route('/<any(clients,fournisseurs):kind>/new', methods=['GET', 'POST'])
def tiers_new(kind):
    tt = TIERS_TYPES[kind]
    if request.method == 'POST':
        vals = _tiers_valeurs(request.form)
        erreur = _tiers_erreur(vals)
        if erreur:
            return refus_saisie(erreur)
        q("""INSERT INTO tiers (type, raison_sociale, matricule_fiscal, adresse, tel, email, notes,
                                rs_taux, sans_relance)
             VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""", (tt['type'],) + vals)
        flash(f"{tt['label']} « {vals[0]} » ajouté.", 'success')
        return go(f'/{kind}')
    return _tiers_formulaire(kind, tt, None)


@app.route('/<any(clients,fournisseurs):kind>/<int:cid>/edit', methods=['GET', 'POST'])
def tiers_edit(kind, cid):
    tt = TIERS_TYPES[kind]
    client = one("SELECT * FROM tiers WHERE id=%s AND type=%s", (cid, tt['type']))
    if not client:
        abort(404)
    if request.method == 'POST':
        vals = _tiers_valeurs(request.form)
        erreur = _tiers_erreur(vals)
        if erreur:
            return refus_saisie(erreur)
        q("""UPDATE tiers SET raison_sociale=%s, matricule_fiscal=%s, adresse=%s, tel=%s,
                 email=%s, notes=%s, rs_taux=%s, sans_relance=%s, updated_at=now()
             WHERE id=%s""", vals + (cid,))
        flash(f"{tt['label']} « {vals[0]} » mis à jour.", 'success')
        return go(f'/{kind}')
    return _tiers_formulaire(kind, tt, client)


@app.route('/<any(clients,fournisseurs):kind>/<int:cid>/delete', methods=['POST'])
def tiers_delete(kind, cid):
    tt = TIERS_TYPES[kind]
    nbd = one("SELECT COUNT(*) AS n FROM documents WHERE tiers_id=%s", (cid,))['n']
    if nbd:
        flash(f"Suppression impossible : {nbd} document(s) sont rattachés à ce "
              f"{tt['label'].lower()}.", 'error')
    else:
        tiers = one("SELECT raison_sociale FROM tiers WHERE id=%s AND type=%s", (cid, tt['type']))
        q("DELETE FROM tiers WHERE id=%s AND type=%s", (cid, tt['type']))
        flash(f"{tt['label']} supprimé.", 'warning')
        if tiers:               # retour en arrière sur sa fiche : ramené à la liste, sans page d'erreur
            noter_suppression(f'/{kind}/{cid}', f'/{kind}', f"{tt['label']} « {tiers['raison_sociale'][:50]} »")
    return go(f'/{kind}')


@app.route('/api/clients')
def api_clients():
    return jsonify(rows("SELECT id, raison_sociale, matricule_fiscal, adresse, tel, email "
                        "FROM tiers WHERE type='client' ORDER BY raison_sociale"))


# ─── CATALOGUE D'ARTICLES ET DE SERVICES ──────────────────────────────────────
def _article_valeurs(f):
    return (f.get('reference', '').strip()[:40], f.get('designation', '').strip()[:300],
            to_num(f.get('prix_vente'), 0, lo=0), to_num(f.get('prix_achat'), 0, lo=0),
            to_num(f.get('tva'), 19, lo=0, hi=100), f.get('unite', '').strip()[:20],
            bool(f.get('actif')))


@app.route('/articles')
def articles():
    rech = request.args.get('q', '').strip()[:60]
    sql, params = "SELECT * FROM articles", []
    if rech:
        sql += " WHERE designation ILIKE %s OR reference ILIKE %s"
        params = ['%' + rech.replace('%', '').replace('_', '') + '%'] * 2
    return render_template('articles.html', rech=rech,
                           articles=rows(sql + " ORDER BY actif DESC, designation, id", params))


CHAMPS_ARTICLE = ('reference', 'designation', 'prix_vente', 'prix_achat', 'tva', 'unite', 'actif')


def _article_form(article):
    """Formulaire d'un article. Ses valeurs : celles de la fiche (vides pour une création), ou celles d'une saisie
    refusée juste avant, rendues telles qu'elles ont été tapées (app.refus_saisie)."""
    taux = get_tva_options()
    # Nouvel article : 19 % proposé s'il fait partie des taux de la société, sinon le premier de ses taux
    v = dict(zip(CHAMPS_ARTICLE, ('', '', 0.0, 0.0, 19 if 19 in taux or not taux else taux[0], '', True)))
    if article:
        v.update({champ: article[champ] for champ in CHAMPS_ARTICLE})
    saisie = saisie_gardee()
    if saisie:
        v.update(zip(CHAMPS_ARTICLE, _article_valeurs(saisie)))
    return render_template('article_form.html', article=article, v=v, TVA_OPTIONS=taux)


@app.route('/articles/new', methods=['GET', 'POST'])
def article_new():
    if request.method == 'POST':
        vals = _article_valeurs(request.form)
        if not vals[1]:
            return refus_saisie('La désignation est obligatoire.')
        q("""INSERT INTO articles (reference, designation, prix_vente, prix_achat, tva, unite, actif)
             VALUES (%s,%s,%s,%s,%s,%s,%s)""", vals)
        flash(f'Article « {vals[1][:80]} » ajouté au catalogue.', 'success')
        return go('/articles')
    return _article_form(None)


@app.route('/articles/<int:aid>/edit', methods=['GET', 'POST'])
def article_edit(aid):
    article = one("SELECT * FROM articles WHERE id=%s", (aid,))
    if not article:
        abort(404)
    if request.method == 'POST':
        vals = _article_valeurs(request.form)
        if not vals[1]:
            return refus_saisie('La désignation est obligatoire.')
        q("""UPDATE articles SET reference=%s, designation=%s, prix_vente=%s, prix_achat=%s,
                 tva=%s, unite=%s, actif=%s, updated_at=now() WHERE id=%s""", vals + (aid,))
        flash(f'Article « {vals[1][:80]} » mis à jour.', 'success')
        return go('/articles')
    return _article_form(article)


@app.route('/articles/<int:aid>/delete', methods=['POST'])
def article_delete(aid):
    article = one("SELECT designation FROM articles WHERE id=%s", (aid,))
    if not article:
        abort(404)
    # Les documents gardent leur propre copie des lignes : supprimer un article ne les touche pas
    q("DELETE FROM articles WHERE id=%s", (aid,))
    flash(f"Article « {article['designation'][:80]} » retiré du catalogue.", 'warning')
    noter_suppression(f'/articles/{aid}', '/articles', f"Article « {article['designation'][:50]} »")
    return go('/articles')


# ─── EXERCICES ────────────────────────────────────────────────────────────────
@app.route('/exercices')
def exercices():
    # Reprendre les années ayant des documents mais absentes de la table
    q("""INSERT INTO exercices (annee, libelle)
         SELECT DISTINCT exercice, 'Exercice ' || exercice FROM documents WHERE exercice <> ''
         ON CONFLICT (annee) DO NOTHING""")
    data = rows("""SELECT e.*, COUNT(d.id) AS nb_docs
                   FROM exercices e LEFT JOIN documents d ON d.exercice = e.annee
                   GROUP BY e.id ORDER BY e.annee DESC""")
    return render_template('exercices.html', exercices=data)


def _activer_exercice(annee):
    q("UPDATE exercices SET actif = (annee = %s)", (annee,))
    q("UPDATE societe SET exercice_courant=%s WHERE id=1", (annee,))


@app.route('/exercices/new', methods=['POST'])
def exercice_new():
    f = request.form
    annee = f.get('annee', '').strip()
    if not re.fullmatch(r'\d{4}', annee):
        flash("L'année doit comporter 4 chiffres.", 'error')
        return go('/exercices')
    if one("SELECT 1 AS x FROM exercices WHERE annee=%s", (annee,)):
        flash(f"L'exercice {annee} existe déjà.", 'error')
        return go('/exercices')
    q("""INSERT INTO exercices (annee, libelle, date_debut, date_fin, debut_num)
         VALUES (%s,%s,%s,%s,%s)""",
      (annee, f.get('libelle', '').strip() or f'Exercice {annee}',
       to_date(f.get('date_debut')) or date(int(annee), 1, 1),
       to_date(f.get('date_fin')) or date(int(annee), 12, 31),
       int(to_num(f.get('debut_num'), 1, lo=1))))
    if f.get('actif'):
        _activer_exercice(annee)
    flash(f'Exercice {annee} créé.', 'success')
    return go('/exercices')


@app.route('/exercices/<int:eid>/activer', methods=['POST'])
def exercice_activer(eid):
    ex = one("SELECT annee FROM exercices WHERE id=%s", (eid,))
    if ex:
        _activer_exercice(ex['annee'])
        flash(f"Exercice {ex['annee']} défini comme exercice courant.", 'success')
    return go('/exercices')


@app.route('/exercices/<int:eid>/edit', methods=['POST'])
def exercice_edit(eid):
    f = request.form
    q("UPDATE exercices SET libelle=%s, date_debut=%s, date_fin=%s, debut_num=%s WHERE id=%s",
      (f.get('libelle', '').strip(), to_date(f.get('date_debut')), to_date(f.get('date_fin')),
       int(to_num(f.get('debut_num'), 1, lo=1)), eid))
    flash('Exercice mis à jour.', 'success')
    return go('/exercices')


@app.route('/exercices/<int:eid>/delete', methods=['POST'])
def exercice_delete(eid):
    ex = one("""SELECT e.annee, e.actif, COUNT(d.id) AS nb_docs
                FROM exercices e LEFT JOIN documents d ON d.exercice = e.annee
                WHERE e.id=%s GROUP BY e.id""", (eid,))
    if not ex:
        return go('/exercices')
    if ex['nb_docs']:
        flash(f"Suppression impossible : l'exercice {ex['annee']} contient "
              f"{ex['nb_docs']} document(s).", 'error')
    else:
        q("DELETE FROM exercices WHERE id=%s", (eid,))
        if ex['actif']:
            q("UPDATE societe SET exercice_courant='' WHERE id=1")
        flash(f"Exercice {ex['annee']} supprimé.", 'warning')
    return go('/exercices')
