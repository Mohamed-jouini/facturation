"""Console de la plateforme : sociétés clientes et comptes de l'hébergeur.

La console crée, suspend et supprime les espaces des sociétés, et dépanne leurs comptes
(nouvel administrateur, mot de passe provisoire). Elle n'affiche jamais leurs factures ni leurs
clients : seulement des compteurs. Chaque intervention est notée dans le journal de la plateforme
et dans celui de la société concernée, qui en garde donc la trace.
"""
import time

from flask import abort, flash, g, render_template, request, session
from psycopg import sql
from werkzeug.security import check_password_hash, generate_password_hash

from app import (FENETRE_MIN, MARQUE_PLATEFORME, MSG_IDENTIFIANT, PREFIXE_SCHEMA, RE_CODE,
                 RE_IDENTIFIANT, _HASH_LEURRE, app, connexion_bloquee, creer_espace, go, journal_pf,
                 mdp_erreur, noter_echec, noter_suppression, one, oublier_suppression, q, refus_connexion, rows,
                 accueil_session, supprimer_espace)


def _sq(code, texte):
    """Requête sur les tables d'une société : « {s} » est remplacé par le nom de son schéma."""
    return sql.SQL(texte).format(s=sql.Identifier(PREFIXE_SCHEMA + code))


def _espace(code):
    """Fiche d'une société du registre (404 si le code est inconnu)."""
    esp = None
    if RE_CODE.fullmatch(code):
        esp = one("""SELECT e.*, EXISTS (SELECT 1 FROM pg_namespace n WHERE n.nspname = %s) AS pret
                     FROM public.espaces e WHERE e.code = %s""", (PREFIXE_SCHEMA + code, code))
    if not esp:
        abort(404)
    g.pf_espace = code                       # repris dans le journal de la plateforme
    return esp


def _stats(code):
    """Compteurs d'une société : aucun contenu de document n'est lu."""
    return one(_sq(code, """
        SELECT (SELECT COUNT(*) FROM {s}.users WHERE actif) AS nb_users,
               (SELECT COUNT(*) FROM {s}.documents) AS nb_docs,
               (SELECT MAX(ts) FROM {s}.journal WHERE action = 'Connexion') AS derniere_connexion,
               (SELECT COALESCE(SUM(pg_total_relation_size(c.oid)), 0)::bigint
                  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                 WHERE n.nspname = %s AND c.relkind = 'r') AS taille"""), (PREFIXE_SCHEMA + code,))


def _noter_chez(code, detail):
    """Trace de l'intervention dans le journal de la société elle-même."""
    q(_sq(code, "INSERT INTO {s}.journal (username, ip, action, detail) VALUES (%s,%s,'Plateforme',%s)"),
      (('plateforme : ' + g.pf_user['username'])[:60], (request.remote_addr or '')[:60], detail[:300]))


# ─── CONNEXION À LA CONSOLE ───────────────────────────────────────────────────
@app.route('/plateforme/login', methods=['GET', 'POST'])
def pf_login():
    # Déjà connecté, comme administrateur ou comme utilisateur d'une société (flèche « retour » du
    # navigateur) : chacun est renvoyé dans son propre espace
    if request.method == 'GET':
        accueil = accueil_session()
        if accueil:
            return go(accueil)
    if request.method == 'POST':
        ip = request.remote_addr or '?'
        username = request.form.get('username', '').strip()[:60]
        pwd = request.form.get('password', '')[:200]
        # Refus : retour à la page de connexion, jamais une page en réponse à l'envoi (voir app.refus_connexion)
        if connexion_bloquee(MARQUE_PLATEFORME, username, ip):
            journal_pf('Connexion bloquée', 'trop de tentatives', username=username)
            return refus_connexion(f'Trop de tentatives. Réessayez dans {FENETRE_MIN} minutes.', '/plateforme/login')
        user = one("""SELECT * FROM public.plateforme_users
                      WHERE lower(username)=lower(%s) AND actif""", (username,))
        ok = check_password_hash(user['password_hash'] if user else _HASH_LEURRE, pwd)
        if user and ok:
            session.clear()                       # nouvelle session : pas de fixation de session
            session.permanent = True
            session['pf'], session['v'], session['t0'] = user['id'], user['session_ver'], int(time.time())
            journal_pf('Connexion', username=user['username'])
            return go('/plateforme')
        noter_echec(MARQUE_PLATEFORME, username, ip)
        journal_pf('Connexion échouée', username=username)
        return refus_connexion('Identifiant ou mot de passe incorrect.', '/plateforme/login')
    # Même page que la connexion des sociétés, onglet « Administrateur »
    return render_template('login.html', acces='admin')


@app.route('/plateforme/logout', methods=['POST'])
def pf_logout():
    journal_pf('Déconnexion')
    session.clear()
    return go('/plateforme/login')


# ─── SOCIÉTÉS ─────────────────────────────────────────────────────────────────
@app.route('/plateforme')
def pf_accueil():
    societes = rows("""SELECT e.*, EXISTS (SELECT 1 FROM pg_namespace n
                                          WHERE n.nspname = 'soc_' || e.code) AS pret
                       FROM public.espaces e ORDER BY lower(e.nom), e.code""")
    for s in societes:
        s['stats'] = _stats(s['code']) if s['pret'] else None
    return render_template('plateforme.html', societes=societes,
                           nb_actives=sum(1 for s in societes if s['actif']))


@app.route('/plateforme/societes/new', methods=['POST'])
def pf_societe_new():
    f = request.form
    code = f.get('code', '').strip().lower()
    admin = f.get('admin_user', '').strip()
    erreur = mdp_erreur(f.get('password', ''), f.get('confirmation', ''), admin)
    if not erreur:
        try:
            creer_espace(code, f.get('nom', ''), admin, f.get('password', ''),
                         f.get('admin_nom', '').strip() or 'Administrateur')
        except ValueError as e:
            erreur = str(e)
    if erreur:
        flash(erreur, 'error')
        return go('/plateforme#nouvelle')
    g.pf_espace = code
    oublier_suppression(f'/plateforme/societes/{code}')        # code repris d'une société supprimée plus tôt
    flash(f"Société « {f.get('nom', '').strip()[:120]} » créée (code société : {code}). "
          f"Son administrateur « {admin} » devra choisir un nouveau mot de passe à sa première connexion.",
          'success')
    return go(f'/plateforme/societes/{code}')


@app.route('/plateforme/societes/<code>')
def pf_societe(code):
    esp = _espace(code)
    stats = utilisateurs = None
    if esp['pret']:
        stats = _stats(code)
        utilisateurs = rows(_sq(code, """SELECT id, username, nom, role, actif, doit_changer, created_at
                                         FROM {s}.users ORDER BY lower(username)"""))
    return render_template('plateforme_societe.html', esp=esp, stats=stats, utilisateurs=utilisateurs)


@app.route('/plateforme/societes/<code>/edit', methods=['POST'])
def pf_societe_edit(code):
    esp = _espace(code)
    nom = request.form.get('nom', '').strip()[:120]
    if not nom:
        flash('Le nom de la société est obligatoire.', 'error')
    else:
        q("UPDATE public.espaces SET nom=%s, note=%s WHERE id=%s",
          (nom, request.form.get('note', '').strip()[:500], esp['id']))
        flash(f'Société « {nom} » mise à jour.', 'success')
    return go(f'/plateforme/societes/{code}')


@app.route('/plateforme/societes/<code>/etat', methods=['POST'])
def pf_societe_etat(code):
    """Suspend ou réactive une société. La suspension coupe aussitôt les sessions de ses utilisateurs
    et arrête ses relances automatiques ; ses données sont conservées intactes."""
    esp = _espace(code)
    actif = request.form.get('actif') == '1'
    q("UPDATE public.espaces SET actif=%s WHERE id=%s", (actif, esp['id']))
    if esp['pret']:
        _noter_chez(code, 'Espace réactivé' if actif else 'Espace suspendu')
    if actif:
        flash(f"Société « {esp['nom']} » réactivée : ses utilisateurs peuvent de nouveau se connecter.", 'success')
    else:
        flash(f"Société « {esp['nom']} » suspendue : ses utilisateurs sont déconnectés, "
              f"ses données sont conservées.", 'warning')
    return go(f'/plateforme/societes/{code}')


@app.route('/plateforme/societes/<code>/admin', methods=['POST'])
def pf_societe_admin(code):
    """Ajoute un administrateur à une société (par exemple si le sien n'est plus joignable)."""
    esp = _espace(code)
    f = request.form
    username = f.get('username', '').strip()
    if not esp['pret']:
        erreur = 'Les données de cette société sont absentes de la base.'
    elif not RE_IDENTIFIANT.fullmatch(username):
        erreur = MSG_IDENTIFIANT
    elif one(_sq(code, "SELECT 1 AS x FROM {s}.users WHERE lower(username)=lower(%s)"), (username,)):
        erreur = f"L'identifiant « {username} » existe déjà dans cette société."
    else:
        erreur = mdp_erreur(f.get('password', ''), f.get('confirmation', ''), username)
    if erreur:
        flash(erreur, 'error')
    else:
        q(_sq(code, """INSERT INTO {s}.users (username, nom, role, password_hash, doit_changer)
                       VALUES (%s,%s,'admin',%s,TRUE)"""),
          (username, f.get('nom', '').strip()[:80], generate_password_hash(f.get('password', ''))))
        _noter_chez(code, f'Administrateur « {username} » créé')
        flash(f"Administrateur « {username} » créé dans la société « {esp['nom']} » "
              f"(mot de passe provisoire).", 'success')
    return go(f'/plateforme/societes/{code}')


@app.route('/plateforme/societes/<code>/utilisateurs/<int:uid>/mot-de-passe', methods=['POST'])
def pf_societe_mdp(code, uid):
    """Donne un mot de passe provisoire à un utilisateur d'une société et coupe ses sessions."""
    esp = _espace(code)
    if not esp['pret']:
        abort(404)
    cible = one(_sq(code, "SELECT username FROM {s}.users WHERE id=%s"), (uid,))
    if not cible:
        abort(404)
    f = request.form
    erreur = mdp_erreur(f.get('password', ''), f.get('confirmation', ''), cible['username'])
    if erreur:
        flash(erreur, 'error')
    else:
        q(_sq(code, """UPDATE {s}.users SET password_hash=%s, session_ver=session_ver+1, doit_changer=TRUE
                       WHERE id=%s"""), (generate_password_hash(f.get('password', '')), uid))
        _noter_chez(code, f"Mot de passe de « {cible['username']} » réinitialisé")
        flash(f"Mot de passe de « {cible['username']} » ({esp['nom']}) réinitialisé : "
              f"il devra en choisir un nouveau à sa prochaine connexion.", 'success')
    return go(f'/plateforme/societes/{code}')


@app.route('/plateforme/societes/<code>/delete', methods=['POST'])
def pf_societe_delete(code):
    """Suppression définitive : société suspendue au préalable, code retapé pour confirmer."""
    esp = _espace(code)
    if esp['actif']:
        flash("Suspendez d'abord cette société : une société active ne se supprime pas.", 'error')
    elif request.form.get('confirmation', '').strip().lower() != code:
        flash('Suppression annulée : le code retapé ne correspond pas.', 'error')
    else:
        supprimer_espace(code)
        flash(f"Société « {esp['nom']} » (code {code}) supprimée définitivement, avec toutes ses données.",
              'warning')
        # Retour en arrière sur sa fiche (flèche du navigateur) : ramené à la liste des sociétés, sans page d'erreur
        noter_suppression(f'/plateforme/societes/{code}', '/plateforme', f"Société « {esp['nom'][:50]} »")
        return go('/plateforme')
    return go(f'/plateforme/societes/{code}')


# ─── OPÉRATEURS DE LA PLATEFORME ──────────────────────────────────────────────
@app.route('/plateforme/operateurs')
def pf_operateurs():
    data = rows("""SELECT id, username, nom, actif, doit_changer, created_at
                   FROM public.plateforme_users ORDER BY lower(username)""")
    return render_template('plateforme_operateurs.html', operateurs=data)


@app.route('/plateforme/operateurs/new', methods=['POST'])
def pf_operateur_new():
    f = request.form
    username = f.get('username', '').strip()
    if not RE_IDENTIFIANT.fullmatch(username):
        erreur = MSG_IDENTIFIANT
    elif one("SELECT 1 AS x FROM public.plateforme_users WHERE lower(username)=lower(%s)", (username,)):
        erreur = f"L'identifiant « {username} » existe déjà."
    else:
        erreur = mdp_erreur(f.get('password', ''), f.get('confirmation', ''), username)
    if erreur:
        flash(erreur, 'error')
    else:
        q("""INSERT INTO public.plateforme_users (username, nom, password_hash, doit_changer)
             VALUES (%s,%s,%s,TRUE)""",
          (username, f.get('nom', '').strip()[:80], generate_password_hash(f.get('password', ''))))
        flash(f'Opérateur « {username} » créé (mot de passe provisoire).', 'success')
    return go('/plateforme/operateurs')


def _operateur(oid):
    cible = one("SELECT id, username FROM public.plateforme_users WHERE id=%s", (oid,))
    if not cible:
        abort(404)
    return cible


@app.route('/plateforme/operateurs/<int:oid>/edit', methods=['POST'])
def pf_operateur_edit(oid):
    cible = _operateur(oid)
    actif = request.form.get('actif') == '1'
    if oid == g.pf_user['id'] and not actif:
        # Garantit qu'il reste toujours au moins un opérateur actif
        flash('Vous ne pouvez pas désactiver votre propre compte.', 'error')
    else:
        # Le compte est relu à chaque requête : une désactivation coupe aussitôt ses sessions
        q("UPDATE public.plateforme_users SET nom=%s, actif=%s WHERE id=%s",
          (request.form.get('nom', '').strip()[:80], actif, oid))
        flash(f"Opérateur « {cible['username']} » mis à jour ({'actif' if actif else 'désactivé'}).", 'success')
    return go('/plateforme/operateurs')


@app.route('/plateforme/operateurs/<int:oid>/mot-de-passe', methods=['POST'])
def pf_operateur_mdp(oid):
    cible = _operateur(oid)
    f = request.form
    erreur = mdp_erreur(f.get('password', ''), f.get('confirmation', ''), cible['username'])
    if erreur:
        flash(erreur, 'error')
    else:
        lui_meme = oid == g.pf_user['id']
        ver = one("""UPDATE public.plateforme_users
                     SET password_hash=%s, session_ver=session_ver+1, doit_changer=%s
                     WHERE id=%s RETURNING session_ver""",
                  (generate_password_hash(f.get('password', '')), not lui_meme, oid))['session_ver']
        if lui_meme:
            session['v'] = ver
        flash(f"Mot de passe de l'opérateur « {cible['username']} » réinitialisé.", 'success')
    return go('/plateforme/operateurs')


@app.route('/plateforme/operateurs/<int:oid>/delete', methods=['POST'])
def pf_operateur_delete(oid):
    cible = _operateur(oid)
    if oid == g.pf_user['id']:
        flash('Vous ne pouvez pas supprimer votre propre compte.', 'error')
    else:
        q("DELETE FROM public.plateforme_users WHERE id=%s", (oid,))
        flash(f"Opérateur « {cible['username']} » supprimé.", 'warning')
    return go('/plateforme/operateurs')


# ─── MON COMPTE ET JOURNAL ────────────────────────────────────────────────────
@app.route('/plateforme/compte')
def pf_compte():
    return render_template('plateforme_compte.html')


@app.route('/plateforme/compte/mot-de-passe', methods=['POST'])
def pf_mot_de_passe():
    f = request.form
    user = one("SELECT * FROM public.plateforme_users WHERE id=%s", (g.pf_user['id'],))
    nouveau = f.get('nouveau', '')
    if not check_password_hash(user['password_hash'], f.get('actuel', '')[:200]):
        flash('Mot de passe actuel incorrect.', 'error')
    elif nouveau == f.get('actuel', ''):
        flash("Le nouveau mot de passe doit être différent de l'ancien.", 'error')
    elif (err := mdp_erreur(nouveau, f.get('confirmation', ''), user['username'])):
        flash(err, 'error')
    else:
        # session_ver + 1 : toutes les autres sessions de ce compte sont déconnectées
        ver = one("""UPDATE public.plateforme_users
                     SET password_hash=%s, doit_changer=FALSE, session_ver=session_ver+1
                     WHERE id=%s RETURNING session_ver""",
                  (generate_password_hash(nouveau), user['id']))['session_ver']
        session['v'] = ver
        flash('Mot de passe modifié.', 'success')
        return go('/plateforme')
    return go('/plateforme/compte')


@app.route('/plateforme/journal')
def pf_journal():
    filtre = request.args.get('q', '').strip()[:60]
    requete, params = "SELECT * FROM public.plateforme_journal", []
    if filtre:
        requete += (" WHERE username ILIKE %s OR action ILIKE %s OR detail ILIKE %s OR ip ILIKE %s"
                    " OR espace ILIKE %s")
        params = ['%' + filtre.replace('%', '').replace('_', '') + '%'] * 5
    data = rows(requete + " ORDER BY id DESC LIMIT 500", params)
    return render_template('journal.html', lignes=data, filtre=filtre, plateforme=True)
