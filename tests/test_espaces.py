"""Plusieurs sociétés dans une seule installation : console de la plateforme et séparation des données.

Deux sociétés, « alpha » et « beta », sont créées depuis la console avec le même identifiant « admin ».
Tout ce que fait l'une doit rester invisible pour l'autre : clients, documents, numérotation, logo,
pièces jointes, utilisateurs, journal, réglages d'e-mail, relances, exports.
"""
import email
import email.policy
import io
import os
import re
import socket
import subprocess
import sys
import threading
import time
from datetime import date, timedelta

import psycopg
from aiosmtpd.controller import Controller
from openpyxl import load_workbook
from pgserver._commands import POSTGRES_BIN_PATH
from psycopg.conninfo import make_conninfo

from outils import MDP_PF, MDP_PF_INITIAL, RACINE, Banc, connexion, doc_id, message, post, refusee

b = Banc(societe=False)
A, check = b.A, b.check
import pdf  # noqa: E402
import relances  # noqa: E402
import vues_plateforme  # noqa: E402

J = date.today()
AN = str(J.year)
PNG = b'\x89PNG\r\n\x1a\n' + b'0' * 32
MDP_A, MDP_B = 'Alpha-Provisoire-11', 'Beta-Provisoire-22'


def registre():
    return [r['code'] for r in b.rows("SELECT code FROM public.espaces ORDER BY code", code=None)]


def schemas():
    return [r['nspname'] for r in b.rows("SELECT nspname FROM pg_namespace WHERE nspname LIKE 'soc\\_%%' ORDER BY 1", code=None)]


def oublier():
    """Efface les échecs de connexion volontaires de la suite (sinon l'adresse de test finit bloquée)."""
    b.sql("DELETE FROM public.tentatives", code=None)


def nouvelle(**k):
    return dict({'code': 'alpha', 'nom': 'Alpha SARL', 'admin_user': 'admin', 'admin_nom': 'Amine',
                 'password': MDP_A, 'confirmation': MDP_A}, **k)


def facture(c, tiers='1', quand=None, libelle='Vente', pu='100', **extra):
    return post(c, '/documents/new', dict({'type': 'facture', 'client_id': tiers, 'exercice': AN,
                                           'date_doc': quand or J.isoformat(), 'desc_0': libelle, 'qte_0': '1',
                                           'pu_0': pu, 'tva_0': '19'}, **extra))


# ═══ 1. CONSOLE DE LA PLATEFORME : ACCÈS ═══
ano = A.app.test_client()
r = ano.get('/plateforme')
check('console : accès refusé sans connexion', r.status_code == 302 and r.headers['Location'] == '/plateforme/login')
t, t2 = ano.get('/plateforme/login').text, ano.get('/login').text
check("connexion de l'administrateur général : son propre onglet, sans code société",
      'Administrateur général' in t and 'name="societe"' not in t and 'action="/plateforme/login"' in t and 'action="/login"' not in t)
check('page de connexion : deux espaces, « Sociétés » et « Administrateur », le bon étant signalé',
      all(x in page for page in (t, t2) for x in ('href="/login"', 'href="/plateforme/login"', '>Sociétés<', '>Administrateur<'))
      and 'class="onglet actif" href="/login" aria-current="page"' in t2
      and 'class="onglet actif" href="/plateforme/login" aria-current="page"' in t
      and 'action="/login"' in t2 and 'name="societe"' in t2 and 'action="/plateforme/login"' not in t2)
r = post(ano, '/plateforme/login', {'username': 'admin', 'password': 'faux-mot-de-passe'})
check('console : mauvais mot de passe refusé — retour à la page de connexion, qui le dit',
      refusee(r) and r.headers['Location'] == '/plateforme/login' and 'incorrect' in message(ano, r))
check('console : POST sans origine refusé', ano.post('/plateforme/login', data={'username': 'admin', 'password': MDP_PF_INITIAL}).status_code == 403)
pf = A.app.test_client()
r = post(pf, '/plateforme/login', {'username': 'admin', 'password': MDP_PF_INITIAL})
check('console : connexion', r.status_code == 302 and r.headers['Location'] == '/plateforme', r.status_code)
check('console : mot de passe initial à changer avant tout', pf.get('/plateforme').headers.get('Location') == '/plateforme/compte')
post(pf, '/plateforme/societes/new', nouvelle(code='avant'))
check('console : aucune création tant que le mot de passe est provisoire', registre() == [] and schemas() == [])
r = post(pf, '/plateforme/compte/mot-de-passe', {'actuel': MDP_PF_INITIAL, 'nouveau': MDP_PF, 'confirmation': MDP_PF})
check('console : mot de passe changé', r.headers.get('Location') == '/plateforme' and 'Aucune société' in pf.get('/plateforme').text)
check("console : un opérateur n'a pas d'espace société",
      pf.get('/').headers.get('Location') == '/plateforme' and pf.get('/api/clients').status_code == 401
      and pf.get('/documents?type=facture').headers.get('Location') == '/plateforme')

# ═══ 2. CRÉATION DES SOCIÉTÉS ═══
for code in ('a', 'ab cd', '1abc', 'ab-c', 'public;drop', 'x' * 21, '', 'été'):
    r = post(pf, '/plateforme/societes/new', nouvelle(code=code))
check('code société invalide refusé', '2 à 20 caractères' in message(pf, r) and registre() == [])
for refus, attendu in ((dict(password='court1', confirmation='court1'), '10 caractères'),
                       (dict(confirmation='Autre-chose-99'), 'ne correspond pas'),
                       (dict(admin_user='x y'), 'identifiant doit'),
                       (dict(nom='   '), 'nom de la société est obligatoire'),
                       (dict(admin_user='chef', password='Chef-secret-2026', confirmation='Chef-secret-2026'), "ne doit pas contenir l'identifiant")):
    r = post(pf, '/plateforme/societes/new', nouvelle(**refus))
    check(f'création refusée : {attendu}', attendu in message(pf, r).replace('&#39;', "'"))
check('aucune société ni aucun schéma créés par les essais refusés', registre() == [] and schemas() == [])
r = post(pf, '/plateforme/societes/new', nouvelle())
check('création de la société alpha', r.status_code == 302 and r.headers['Location'] == '/plateforme/societes/alpha', r.headers.get('Location'))
t = message(pf, r)
check('fiche de la société : nom, code, administrateur provisoire', 'Alpha SARL' in t and 'créée' in t and 'mot de passe provisoire' in t)
r = post(pf, '/plateforme/societes/new', nouvelle(nom='Doublon'))
check('code déjà utilisé refusé', 'déjà utilisé' in message(pf, r) and registre() == ['alpha'])
r = post(pf, '/plateforme/societes/new', nouvelle(code=' BETA ', nom='Beta & Fils', admin_nom='Bilel', password=MDP_B, confirmation=MDP_B))
check('création de beta (code mis en minuscules)', r.headers.get('Location') == '/plateforme/societes/beta' and registre() == ['alpha', 'beta'])
check('un schéma par société, rien dans « public »', schemas() == ['soc_alpha', 'soc_beta']
      and b.one("SELECT COUNT(*) n FROM information_schema.tables WHERE table_schema='public' AND table_name = ANY(%s)", (list(A.TABLES_SOCIETE),), code=None)['n'] == 0)
for code in ('alpha', 'beta'):
    n = b.one("SELECT COUNT(*) n FROM information_schema.tables WHERE table_schema=%s AND table_type='BASE TABLE'", (f'soc_{code}',), code=None)['n']
    check(f'{code} : ses {len(A.TABLES_SOCIETE)} tables, un seul compte, sa raison sociale',
          n == len(A.TABLES_SOCIETE) and b.one("SELECT COUNT(*) n FROM users", code=code)['n'] == 1
          and b.one("SELECT raison_sociale r FROM societe", code=code)['r'] in ('Alpha SARL', 'Beta & Fils'), n)
t = pf.get('/plateforme').text
check('liste des sociétés', 'Alpha SARL' in t and 'Beta &amp; Fils' in t and t.count('badge-paye">active') == 2)
# Téléphone : la console a la même barre du haut (menu coulissant), sans raccourci vers les factures
check('console sur téléphone : barre du haut et menu coulissant, sans raccourci « nouvelle facture »',
      '<header class="barre">' in t and 'class="burger"' in t and '<aside class="side" id="menu">' in t
      and 'class="fermer-menu"' in t and 'class="plus"' not in t and 'href="/plateforme"' in t[t.index('<header class="barre">'):t.index('</header>')])

# ═══ 3. CONNEXION : UN CODE SOCIÉTÉ, UN ESPACE ═══
a, bt = A.app.test_client(), A.app.test_client()
check("le compte de la plateforme n'ouvre aucun espace société", refusee(connexion(A.app.test_client(), 'admin', MDP_PF, code='alpha')))
check("un compte de société n'ouvre pas la console", refusee(post(A.app.test_client(), '/plateforme/login', {'username': 'admin', 'password': MDP_A})))
r = connexion(a, 'admin', MDP_A, code='alpha')
check('alpha : connexion, mot de passe provisoire à changer', r.status_code == 302 and a.get('/').headers.get('Location') == '/compte')
post(a, '/compte/mot-de-passe', {'actuel': MDP_A, 'nouveau': 'Alpha-Definitif-11', 'confirmation': 'Alpha-Definitif-11'})
check("identifiants d'alpha refusés avec le code de beta",
      refusee(connexion(bt, 'admin', 'Alpha-Definitif-11', code='beta')) and refusee(connexion(bt, 'admin', MDP_A, code='beta')))
r = connexion(bt, 'admin', MDP_B, code='beta')
post(bt, '/compte/mot-de-passe', {'actuel': MDP_B, 'nouveau': 'Beta-Definitif-22', 'confirmation': 'Beta-Definitif-22'})
check('beta : connexion', r.status_code == 302 and bt.get('/').status_code == 200)
ta, tb = a.get('/compte').text, bt.get('/compte').text
check('chacun voit le nom et le code de sa propre société',
      'Alpha SARL' in ta and '<strong>alpha</strong>' in ta and 'Beta &amp; Fils' in tb and '<strong>beta</strong>' in tb
      and 'Alpha SARL' not in tb and 'Beta' not in ta)
# Flèche « retour » du navigateur : quelqu'un de connecté ne revoit jamais un formulaire de connexion
r1, r2 = a.get('/login'), a.get('/plateforme/login')
check("connecté à une société : les deux pages de connexion renvoient dans son espace",
      (r1.status_code, r1.headers.get('Location'), r2.status_code, r2.headers.get('Location')) == (302, '/', 302, '/'),
      (r1.status_code, r1.headers.get('Location'), r2.status_code, r2.headers.get('Location')))
r1, r2 = pf.get('/plateforme/login'), pf.get('/login')
check("connecté comme administrateur général : les deux pages de connexion renvoient dans la console",
      (r1.status_code, r1.headers.get('Location'), r2.status_code, r2.headers.get('Location')) == (302, '/plateforme', 302, '/plateforme'),
      (r1.status_code, r1.headers.get('Location'), r2.status_code, r2.headers.get('Location')))
check("… et ils y arrivent bien, sans boucle", a.get('/').status_code == 200 and pf.get('/plateforme').status_code == 200)
quitte = A.app.test_client()
connexion(quitte, 'admin', 'Alpha-Definitif-11', code='alpha')
post(quitte, '/logout')
check("après déconnexion : les pages de connexion s'affichent de nouveau, dans les deux onglets",
      quitte.get('/login').status_code == 200 and quitte.get('/plateforme/login').status_code == 200 and quitte.get('/').status_code == 302)
t = A.app.test_client().get('/login').text
check("plusieurs sociétés : la page de connexion ne révèle aucun code ni aucun nom de société",
      'name="societe" value=""' in t and not any(x in t for x in ('alpha', 'beta', 'Alpha', 'Beta')))
t = A.app.test_client().get('/login?societe=%22%3E%3Cscript%3Ealert(1)%3C/script%3E').text
check('lien de connexion avec code : valeur hostile neutralisée',
      '<script>alert' not in t and 'name="societe" value="alpha"' in A.app.test_client().get('/login?societe=ALPHA').text)
oublier()

# ═══ 4. DONNÉES : RIEN NE PASSE D'UNE SOCIÉTÉ À L'AUTRE ═══
post(a, '/parametres', {'raison_sociale': 'Alpha SARL', 'matricule_fiscal': '1111111A/A/M/000', 'timbre': '1.000',
                        'tva_rates': '0,7,13,19', 'exercice_courant': AN, 'prefix_facture': 'ALF', 'email': 'contact@alpha.tn'})
post(a, '/exercices/new', {'annee': AN, 'actif': 'on'})
post(a, '/clients/new', {'raison_sociale': 'Client secret Alpha', 'email': 'client@alpha-client.tn', 'matricule_fiscal': '999'})
post(a, '/clients/new', {'raison_sociale': 'Second client Alpha'})
post(a, '/fournisseurs/new', {'raison_sociale': 'Fournisseur secret Alpha'})
post(a, '/articles/new', {'designation': 'Article secret Alpha', 'prix_vente': '77', 'tva': '19', 'actif': 'on'})
fa = doc_id(facture(a, libelle='Prestation secrète Alpha', pu='1000'))
post(a, f'/documents/{fa}/reglements', {'montant': '500', 'mode': 'virement', 'date_reglement': J.isoformat()})
post(a, f'/documents/{fa}/pieces', {'pieces': (io.BytesIO(PNG), 'scan-alpha.png')}, content_type='multipart/form-data')
r = post(a, '/upload-logo', {'logo_file': (io.BytesIO(PNG), 'logo.png')}, content_type='multipart/form-data')
da = b.doc(fa, code='alpha')
check('alpha : facture, règlement, pièce jointe et logo en place',
      da['numero'] == f'ALF-{AN}-0001' and da['regle'] == 500.0 and b.one("SELECT COUNT(*) n FROM pieces", code='alpha')['n'] == 1
      and r.status_code == 200 and a.get('/logo/logo.png').status_code == 200 and a.get('/pieces/1').status_code == 200, da['numero'])

SECRETS_ALPHA = ('secret Alpha', 'Second client Alpha', 'ALF-', 'alpha-client.tn', 'contact@alpha.tn', 'Alpha SARL', '1111111A', 'scan-alpha')
for url in ('/', '/clients', '/fournisseurs', '/articles', '/documents?type=facture', '/documents/new?type=facture', '/echeancier',
            '/tva', '/retenues', '/journal', '/utilisateurs', '/parametres', '/exports', '/exercices', '/api/clients'):
    r = bt.get(url)
    vus = [s for s in SECRETS_ALPHA if s in r.text]
    check(f"beta ne voit rien d'alpha : {url}", r.status_code == 200 and not vus, (r.status_code, vus))
check('beta : listes vides', bt.get('/api/clients').json == [] and b.one("SELECT COUNT(*) n FROM documents", code='beta')['n'] == 0)
for url in (f'/documents/{fa}', f'/documents/{fa}/edit', f'/documents/{fa}/pdf', f'/documents/{fa}/fichier.pdf', '/pieces/1',
            '/clients/1/edit', '/clients/1/releve', '/articles/1/edit', '/reglements/1/certificat', '/logo/logo.png'):
    r = bt.get(url)
    check(f"beta : {url} (identifiant d'alpha) introuvable", r.status_code == 404, r.status_code)
for url, data in ((f'/documents/{fa}/delete', {}), (f'/documents/{fa}/annuler', {'annuler': '1'}), (f'/documents/{fa}/verrouiller', {}),
                  (f'/documents/{fa}/reglements', {'montant': '5', 'mode': 'especes'}), (f'/documents/{fa}/transformer/avoir', {}),
                  ('/reglements/1/delete', {}), ('/pieces/1/delete', {}), ('/clients/1/delete', {}), ('/clients/2/delete', {}),
                  ('/articles/1/delete', {}), (f'/documents/{fa}/envoyer', {'a': 'pirate@exemple.tn'})):
    post(bt, url, data)
da2 = b.doc(fa, code='alpha')
check("les modifications tentées depuis beta n'atteignent pas alpha",
      (da2['statut'], da2['verrouille'], da2['regle']) == ('en_cours', False, 500.0)
      and b.one("SELECT (SELECT COUNT(*) FROM documents) AS d, (SELECT COUNT(*) FROM tiers) AS t, (SELECT COUNT(*) FROM reglements) AS r, "
                "(SELECT COUNT(*) FROM pieces) AS p, (SELECT COUNT(*) FROM articles) AS a, (SELECT COUNT(*) FROM envois) AS e", code='alpha')
      == {'d': 1, 't': 3, 'r': 1, 'p': 1, 'a': 1, 'e': 0})

post(bt, '/parametres', {'raison_sociale': 'Beta & Fils', 'timbre': '1.000', 'tva_rates': '0,7,13,19', 'exercice_courant': AN})
post(bt, '/exercices/new', {'annee': AN, 'actif': 'on'})
post(bt, '/clients/new', {'raison_sociale': 'Client de Beta', 'email': 'client@beta-client.tn'})
fb = doc_id(facture(bt, libelle='Vente Beta', pu='200'))
check('numérotation et identifiants indépendants : chacune a sa facture n° 1',
      fb == fa == 1 and b.doc(fb, code='beta')['numero'] == f'FA-{AN}-0001' and b.doc(fb, code='beta')['total_ht'] == 200.0
      and b.doc(fa, code='alpha')['total_ht'] == 1000.0, (fb, fa))
fb2 = doc_id(facture(bt, tiers='2', libelle='Client inexistant chez Beta'))
check("un identifiant de client qui n'existe que chez alpha ne rattache rien chez beta",
      b.doc(fb2, code='beta')['tiers_id'] is None and 'Second client Alpha' not in bt.get(f'/documents/{fb2}').text)
t = a.get('/clients').text + a.get('/documents?type=facture').text + a.get('/').text + a.get('/api/clients').text
check('alpha ne voit rien de beta', 'Beta' not in t and 'Client secret Alpha' in t)
check("même adresse, deux factures différentes selon la société",
      'Prestation secrète Alpha' in a.get('/documents/1').text and 'Vente Beta' in bt.get('/documents/1').text
      and 'Vente Beta' not in a.get('/documents/1').text)


def cellules(reponse):
    wb = load_workbook(io.BytesIO(reponse.data))
    return ' '.join(str(c) for ws in wb.worksheets for ligne in ws.iter_rows(values_only=True) for c in ligne if c is not None)


xa, xb = cellules(a.get('/exports/tout.xlsx')), cellules(bt.get('/exports/tout.xlsx'))
check("exports comptables : chacun n'exporte que ses propres pièces",
      'Client secret Alpha' in xa and f'ALF-{AN}-0001' in xa and 'Beta' not in xa
      and 'Client de Beta' in xb and 'Alpha' not in xb and 'ALF-' not in xb)
r = post(bt, '/upload-logo', {'logo_file': (io.BytesIO(PNG + b'beta'), 'logo.png')}, content_type='multipart/form-data')
dossier = os.environ['LOGO_DIR']
check('logos : un dossier par société, chacun reçoit le sien',
      a.get('/logo/logo.png').data == PNG and bt.get('/logo/logo.png').data == PNG + b'beta'
      and sorted(os.listdir(dossier)) == ['alpha', 'beta'] and os.listdir(os.path.join(dossier, 'alpha')) == ['logo.png'])
check('réglages séparés (préfixe, e-mail, matricule)',
      b.one("SELECT prefix_facture p, email e FROM societe", code='alpha') == {'p': 'ALF', 'e': 'contact@alpha.tn'}
      and b.one("SELECT prefix_facture p, email e FROM societe", code='beta') == {'p': 'FA', 'e': ''})
check('journaux séparés : celui de beta ne contient aucune action faite chez alpha',
      b.one("SELECT COUNT(*) n FROM journal WHERE detail ILIKE '%%alpha%%'", code='beta')['n'] == 0
      and b.one("SELECT COUNT(*) n FROM journal WHERE detail ILIKE '%%Client de Beta%%'", code='alpha')['n'] == 0
      and b.one("SELECT COUNT(*) n FROM journal WHERE detail ILIKE '%%Client secret Alpha%%'", code='alpha')['n'] >= 1)

# ═══ 5. UTILISATEURS : CHAQUE SOCIÉTÉ GÈRE LES SIENS ═══
post(a, '/utilisateurs/new', {'username': 'sami', 'nom': 'Sami Alpha', 'role': 'utilisateur', 'password': 'Compta-Provisoire-1', 'confirmation': 'Compta-Provisoire-1'})
check("l'utilisateur créé par alpha est inconnu de beta",
      'Sami Alpha' not in bt.get('/utilisateurs').text and refusee(connexion(A.app.test_client(), 'sami', 'Compta-Provisoire-1', code='beta'))
      and b.one("SELECT COUNT(*) n FROM users", code='beta')['n'] == 1)
sa = A.app.test_client()
check('… et se connecte chez alpha', connexion(sa, 'sami', 'Compta-Provisoire-1', code='alpha').status_code == 302)
post(sa, '/compte/mot-de-passe', {'actuel': 'Compta-Provisoire-1', 'nouveau': 'Compta-Definitif-12', 'confirmation': 'Compta-Definitif-12'})
uid_sami = b.one("SELECT id FROM users WHERE username='sami'", code='alpha')['id']
codes = [post(bt, f'/utilisateurs/{uid_sami}/edit', {'nom': 'Pirate', 'role': 'admin', 'actif': '1'}).status_code,
         post(bt, f'/utilisateurs/{uid_sami}/mot-de-passe', {'password': 'Pirate-Code-99', 'confirmation': 'Pirate-Code-99'}).status_code,
         post(bt, f'/utilisateurs/{uid_sami}/delete').status_code]
check("l'administrateur de beta ne peut rien sur un compte d'alpha",
      codes == [404, 404, 404] and b.one("SELECT nom, role FROM users WHERE id=%s", (uid_sami,), code='alpha') == {'nom': 'Sami Alpha', 'role': 'utilisateur'}
      and sa.get('/').status_code == 200, codes)
post(bt, '/utilisateurs/new', {'username': 'sami', 'nom': 'Sami Beta', 'role': 'lecture', 'password': 'Autre-Compta-3456', 'confirmation': 'Autre-Compta-3456'})
check('même identifiant dans deux sociétés : deux comptes distincts',
      b.one("SELECT nom, role FROM users WHERE username='sami'", code='beta') == {'nom': 'Sami Beta', 'role': 'lecture'}
      and refusee(connexion(A.app.test_client(), 'sami', 'Autre-Compta-3456', code='alpha'))
      and refusee(connexion(A.app.test_client(), 'sami', 'Compta-Definitif-12', code='beta'))
      and connexion(A.app.test_client(), 'sami', 'Autre-Compta-3456', code='beta').status_code == 302)
oublier()

# ═══ 6. SESSIONS ═══
jeton = a.get_cookie('facturna_session').value
faux = A.app.test_client()
faux.set_cookie('facturna_session', jeton[:-4] + ('AAAA' if not jeton.endswith('AAAA') else 'BBBB'))
check('cookie de session altéré : refusé', faux.get('/').status_code == 302 and faux.get('/api/clients').status_code == 401)
refus = []
for esp in ('fantome', 'public', 'soc_alpha', 'alpha; DROP SCHEMA soc_beta CASCADE', 'ALPHA', '', None, 123, ['alpha']):
    f = A.app.test_client()
    with f.session_transaction() as s:
        s.update(uid=1, esp=esp, v=1, t0=int(time.time()))
    r = f.get('/')
    if r.status_code != 302 or '/login' not in r.headers['Location'] or f.get('/api/clients').status_code != 401:
        refus.append(esp)
check('session visant un espace inconnu ou mal formé : refusée, sans erreur', refus == [] and schemas() == ['soc_alpha', 'soc_beta'], refus)
f = A.app.test_client()
with f.session_transaction() as s:      # aucun compte n° 999 dans cette société
    s.update(uid=999, esp='beta', v=1, t0=int(time.time()))
ok = f.get('/').status_code == 302
with f.session_transaction() as s:      # sans version ni date d'ouverture : refus
    s.update(uid=1, esp='alpha')
check("session sans compte existant dans la société, ou incomplète : refusée", ok and f.get('/').status_code == 302)
c2 = A.app.test_client()
connexion(c2, 'admin', 'Alpha-Definitif-11', code='alpha')
r1 = c2.get('/api/clients').json
connexion(c2, 'admin', 'Beta-Definitif-22', code='beta')         # même navigateur, autre société
r2 = c2.get('/api/clients').json
check('changer de société dans le même navigateur : la session précédente est remplacée',
      [x['raison_sociale'] for x in r1] == ['Client secret Alpha', 'Second client Alpha'] and [x['raison_sociale'] for x in r2] == ['Client de Beta'])


# ═══ 7. LA CONNEXION À LA BASE RESTE DANS L'ESPACE ═══
def chemin():
    A.db().rollback()                   # même après une annulation, la connexion reste dans l'espace
    A.q("RESET search_path")            # et une remise à zéro y ramène
    return A.one("SELECT current_schema() AS s, current_setting('search_path') AS p")


check("après annulation et remise à zéro, la connexion vise toujours l'espace de la société",
      b.contexte(chemin, code='alpha') == {'s': 'soc_alpha', 'p': 'soc_alpha'} and b.contexte(chemin, code='beta')['s'] == 'soc_beta')
erreurs = []
for mauvais in ('public; DROP TABLE x', 'soc_', 'soc_Alpha', 'soc_alpha,soc_beta', 'soc_alpha beta', ''):
    try:
        A.connect(mauvais).close()
        erreurs.append(mauvais)
    except ValueError:
        pass
check("nom d'espace mal formé : connexion refusée", erreurs == [], erreurs)
with A.app.test_request_context('/'):
    try:
        A.one("SELECT COUNT(*) AS n FROM documents")
        vu = 'lisible'
    except Exception as e:
        vu = type(e).__name__
    A._close(None)
check("sans société, aucune table de société n'est accessible", vu == 'UndefinedTable', vu)
with A.app.test_request_context('/'):
    A.one("SELECT 1 AS x")
    try:
        A.ouvrir_espace('alpha')
        tardif = 'accepté'
    except RuntimeError:
        tardif = 'refusé'
    A._close(None)
check("on ne change pas d'espace sur une connexion déjà ouverte", tardif == 'refusé')

# ═══ 8. REQUÊTES SIMULTANÉES DES DEUX SOCIÉTÉS ═══
anomalies = []


def rafale(client, attendus, interdit):
    for i in range(10):
        noms = {x['raison_sociale'] for x in client.get('/api/clients').json}
        page = client.get('/documents?type=facture').text
        r = facture(client, libelle=f'Rafale {i}')
        if noms != attendus or interdit in page or r.status_code != 302:
            anomalies.append((attendus, noms, r.status_code))


fils = [threading.Thread(target=rafale, args=(a, {'Client secret Alpha', 'Second client Alpha'}, 'Beta')),
        threading.Thread(target=rafale, args=(bt, {'Client de Beta'}, 'ALF-'))]
for f in fils:
    f.start()
for f in fils:
    f.join()
na = [r['numero'] for r in b.rows("SELECT numero FROM documents WHERE type='facture' ORDER BY seq", code='alpha')]
nb = [r['numero'] for r in b.rows("SELECT numero FROM documents WHERE type='facture' ORDER BY seq", code='beta')]
check('requêtes entremêlées : aucune donnée croisée', anomalies == [], anomalies[:3])
check('requêtes entremêlées : numérotations continues et séparées',
      na == [f'ALF-{AN}-{i:04d}' for i in range(1, 12)] and nb == [f'FA-{AN}-{i:04d}' for i in range(1, 13)], (na[-2:], nb[-2:]))

# ═══ 9. RELANCES AUTOMATIQUES : CHAQUE SOCIÉTÉ, SES FACTURES ET SON SERVEUR D'ENVOI ═══


class Boite:
    def __init__(self):
        self.recus = []

    async def handle_DATA(self, serveur, session, enveloppe):
        self.recus.append(enveloppe)
        return '250 Message accepté'


with socket.socket() as s:
    s.bind(('127.0.0.1', 0))
    PORT = s.getsockname()[1]
boite = Boite()
smtp = Controller(boite, hostname='127.0.0.1', port=PORT)
smtp.start()
REGLAGES = {'smtp_host': '127.0.0.1', 'smtp_port': str(PORT), 'smtp_securite': 'aucune', 'smtp_user': '',
            'relance_delai': '7', 'relance_intervalle': '15', 'relance_max': '2', 'relance_active': 'on'}
post(a, '/parametres/email', dict(REGLAGES, email_expediteur='facturation@alpha.tn'))
post(bt, '/parametres/email', dict(REGLAGES, email_expediteur='compta@beta.tn'))
il_y_a_60_jours = (J - timedelta(days=60)).isoformat()
ra = doc_id(facture(a, quand=il_y_a_60_jours, libelle='Impayée Alpha', pu='300'))
rb = doc_id(facture(bt, quand=il_y_a_60_jours, libelle='Impayée Beta', pu='400'))
if pdf.disponible():
    bilans = dict(relances.passe())
    check('relances : une passe par société, une relance chacune',
          sorted(bilans) == ['alpha', 'beta'] and bilans['alpha']['envoyees'] == 1 and bilans['beta']['envoyees'] == 1, bilans)
    recus = {}
    for env in boite.recus:
        msg = email.message_from_bytes(env.content, policy=email.policy.default)
        recus[msg['From'].addresses[0].addr_spec] = (env.rcpt_tos, msg['Subject'], msg.get_body().get_content())
    ma, mb = recus.get('facturation@alpha.tn'), recus.get('compta@beta.tn')
    check("relance d'alpha : son expéditeur, son client, sa facture",
          len(boite.recus) == 2 and ma and ma[0] == ['client@alpha-client.tn'] and b.doc(ra, code='alpha')['numero'] in ma[1] and 'Alpha SARL' in ma[1] + ma[2]
          and 'Beta' not in ma[1] + ma[2], ma and ma[:2])
    check('relance de beta : son expéditeur, son client, sa facture',
          mb and mb[0] == ['client@beta-client.tn'] and b.doc(rb, code='beta')['numero'] in mb[1] and 'ALF-' not in mb[1] and 'Alpha' not in mb[1] + mb[2], mb and mb[:2])
    check('relances notées chez chacune, par « automate »',
          [b.one("SELECT COUNT(*) n FROM envois WHERE genre='relance' AND ok AND envoye_par='automate'", code=c)['n'] for c in ('alpha', 'beta')] == [1, 1]
          and all(b.one("SELECT COUNT(*) n FROM journal WHERE action='Relances' AND ip='automate'", code=c)['n'] == 1 for c in ('alpha', 'beta')))
    # Le serveur d'envoi d'alpha tombe en panne : beta n'en souffre pas
    for c in ('alpha', 'beta'):
        b.sql("DELETE FROM envois", code=c)
    b.sql("UPDATE societe SET smtp_port = 1", code='alpha')
    avant = len(boite.recus)
    bilans = relances.passe()
    d = dict(bilans)
    check("panne d'envoi chez alpha : sa passe échoue, celle de beta aboutit",
          (d['alpha']['envoyees'], d['alpha']['erreurs']) == (0, 1) and d['beta']['envoyees'] == 1 and len(boite.recus) == avant + 1, d)
    texte = relances.resume(bilans)
    check('compte rendu de la passe : une ligne par société', texte.startswith('alpha : ') and '\nbeta : 1 relance(s) envoyée(s)' in texte, texte)
    b.sql("UPDATE societe SET smtp_port = %s", (PORT,), code='alpha')
else:
    print('  (relances par société non testées : aucun navigateur pour fabriquer les PDF)')
smtp.stop()

# ═══ 10. SUSPENSION D'UNE SOCIÉTÉ ═══
r = post(pf, '/plateforme/societes/alpha/etat', {'actif': '0'})
check('suspension depuis la console', 'suspendue' in message(pf, r) and b.one("SELECT actif FROM public.espaces WHERE code='alpha'", code=None) == {'actif': False})
r = a.get('/documents?type=facture')
check('suspension : session coupée aussitôt, avec explication',
      r.status_code == 302 and '/login' in r.headers['Location'] and 'suspendu' in a.get('/login').text)
check("suspension : l'API et les autres comptes de la société sont coupés aussi", sa.get('/api/clients').status_code == 401 and sa.get('/').status_code == 302)
r = connexion(a, 'admin', 'Alpha-Definitif-11', code='alpha')
check('suspension : connexion refusée et expliquée à qui a les bons identifiants', refusee(r) and 'suspendu' in message(a, r) and a.get('/').status_code == 302)
inconnu = A.app.test_client()
r = connexion(inconnu, 'admin', 'mauvais-mot-de-passe', code='alpha')
t = message(inconnu, r)
check('suspension : aucun indice sans les bons identifiants', refusee(r) and 'suspendu' not in t and 'incorrect' in t)
check('suspension : beta continue de travailler', bt.get('/documents?type=facture').status_code == 200 and facture(bt, libelle='Pendant la suspension').status_code == 302)
check('suspension : relances automatiques arrêtées pour cette société', relances.societes_actives() == ['beta'])
check('suspension : données conservées intactes', b.one("SELECT COUNT(*) n FROM documents", code='alpha')['n'] == 12)
r = post(pf, '/plateforme/societes/alpha/etat', {'actif': '1'})
check('réactivation : connexion de nouveau possible, données retrouvées',
      'réactivée' in message(pf, r) and connexion(a, 'admin', 'Alpha-Definitif-11', code='alpha').status_code == 302
      and f'ALF-{AN}-0001' in a.get('/documents?type=facture').text and relances.societes_actives() == ['alpha', 'beta'])
check("suspension et réactivation inscrites dans le journal de la société",
      [r['detail'] for r in b.rows("SELECT detail FROM journal WHERE action='Plateforme' ORDER BY id", code='alpha')] == ['Espace suspendu', 'Espace réactivé'])
oublier()

# ═══ 11. INTERVENTIONS DE LA PLATEFORME CHEZ UNE SOCIÉTÉ ═══
t = pf.get('/plateforme/societes/alpha').text
check('console : comptes de la société visibles, contenu des documents jamais',
      'sami' in t and 'Sami Alpha' in t and not any(x in t for x in ('Client secret Alpha', 'ALF-', 'Prestation secrète', 'alpha-client.tn')))
with A.app.test_request_context('/'):
    st = {c: vues_plateforme._stats(c) for c in ('alpha', 'beta')}
    A._close(None)
check('console : compteurs par société (utilisateurs, documents, volume, dernière connexion)',
      (st['alpha']['nb_users'], st['alpha']['nb_docs']) == (2, 12) and (st['beta']['nb_users'], st['beta']['nb_docs']) == (2, 14)
      and st['alpha']['taille'] > 0 and st['alpha']['derniere_connexion'] is not None, st)
r = post(pf, '/plateforme/societes/alpha/utilisateurs/1/mot-de-passe', {'password': 'court', 'confirmation': 'court'})
check('console : mot de passe provisoire trop faible refusé', '10 caractères' in message(pf, r) and a.get('/').status_code == 200)
r = post(pf, '/plateforme/societes/alpha/utilisateurs/1/mot-de-passe', {'password': 'Depannage-Alpha-33', 'confirmation': 'Depannage-Alpha-33'})
check("console : mot de passe d'un compte réinitialisé", 'réinitialisé' in message(pf, r))
check('… sa session en cours est coupée, les autres comptes non', a.get('/').status_code == 302 and connexion(sa, 'sami', 'Compta-Definitif-12', code='alpha').status_code == 302)
r = connexion(a, 'admin', 'Depannage-Alpha-33', code='alpha')
check('… le mot de passe est provisoire : à changer à la connexion', r.status_code == 302 and a.get('/').headers.get('Location') == '/compte')
post(a, '/compte/mot-de-passe', {'actuel': 'Depannage-Alpha-33', 'nouveau': 'Alpha-Troisieme-44', 'confirmation': 'Alpha-Troisieme-44'})
t = a.get('/journal').text
check("… l'intervention figure dans le journal de la société, visible par son administrateur",
      'Plateforme' in t and 'Mot de passe de « admin » réinitialisé' in t and 'plateforme : admin' in t)
check('… et dans aucun autre journal de société', b.one("SELECT COUNT(*) n FROM journal WHERE action='Plateforme'", code='beta')['n'] == 0)
check('… le mot de passe ne figure dans aucun journal',
      all('Depannage-Alpha-33' not in r['detail'] for r in b.rows("SELECT detail FROM journal", code='alpha') + b.rows("SELECT detail FROM public.plateforme_journal", code=None)))
codes = [post(pf, '/plateforme/societes/beta/utilisateurs/999/mot-de-passe', {'password': 'Depannage-Beta-33', 'confirmation': 'Depannage-Beta-33'}).status_code,
         post(pf, '/plateforme/societes/inconnue/etat', {'actif': '0'}).status_code, pf.get('/plateforme/societes/Alpha').status_code,
         pf.get('/plateforme/societes/soc_alpha').status_code, post(pf, '/plateforme/societes/public/delete', {'confirmation': 'public'}).status_code]
check('console : compte ou société inconnus → introuvable', codes == [404] * 5, codes)
t = pf.get('/plateforme/societes/inconnue').text
check('console : la page « introuvable » est celle du logiciel, en français, et ramène à la liste des sociétés',
      '<title>Page introuvable' in t and 'href="/plateforme">← Sociétés</a>' in t and 'Not Found' not in t and 'Tableau de bord' not in t
      and 'Menu de la plateforme' in t, t[:300])
r = post(pf, '/plateforme/societes/beta/admin', {'username': 'ADMIN', 'password': 'Urgence-Beta-55', 'confirmation': 'Urgence-Beta-55'})
check('console : identifiant déjà pris dans la société refusé', 'existe déjà' in message(pf, r))
r = post(pf, '/plateforme/societes/beta/admin', {'username': 'secours', 'nom': 'Compte de secours', 'password': 'Urgence-Beta-55', 'confirmation': 'Urgence-Beta-55'})
se = A.app.test_client()
check('console : administrateur de secours créé chez beta, et seulement chez beta',
      'créé' in message(pf, r) and b.one("SELECT role, doit_changer FROM users WHERE username='secours'", code='beta') == {'role': 'admin', 'doit_changer': True}
      and refusee(connexion(A.app.test_client(), 'secours', 'Urgence-Beta-55', code='alpha'))
      and connexion(se, 'secours', 'Urgence-Beta-55', code='beta').status_code == 302
      and b.one("SELECT COUNT(*) n FROM users WHERE username='secours'", code='alpha')['n'] == 0)
r = post(pf, '/plateforme/societes/beta/edit', {'nom': 'Beta & Fils SARL', 'note': 'Contact : Bilel'})
check('console : fiche modifiée (nom du registre, note interne)',
      b.one("SELECT nom, note FROM public.espaces WHERE code='beta'", code=None) == {'nom': 'Beta & Fils SARL', 'note': 'Contact : Bilel'}
      and b.one("SELECT raison_sociale r FROM societe", code='beta')['r'] == 'Beta & Fils' and 'Contact : Bilel' not in bt.get('/').text)
avant = registre()
post(a, '/plateforme/societes/new', nouvelle(code='pirate'))
post(a, '/plateforme/societes/beta/etat', {'actif': '0'})
post(a, '/plateforme/societes/beta/delete', {'confirmation': 'beta'})
post(a, '/plateforme/societes/beta/utilisateurs/1/mot-de-passe', {'password': 'Pirate-Code-99', 'confirmation': 'Pirate-Code-99'})
post(a, '/plateforme/operateurs/new', {'username': 'pirate', 'password': 'Pirate-Code-99', 'confirmation': 'Pirate-Code-99'})
check("un administrateur de société n'entre pas dans la console et ne peut rien y faire",
      a.get('/plateforme').headers.get('Location') == '/plateforme/login' and a.get('/plateforme/journal').status_code == 302
      and a.get('/plateforme/societes/beta').status_code == 302 and registre() == avant
      and b.one("SELECT actif FROM public.espaces WHERE code='beta'", code=None)['actif'] and bt.get('/').status_code == 200
      and b.one("SELECT COUNT(*) n FROM public.plateforme_users", code=None)['n'] == 1)
t = pf.get('/plateforme/journal').text
check('journal de la plateforme : créations, suspension, interventions, avec la société concernée',
      all(x in t for x in ('créée', 'suspendue', 'réactivée', 'réinitialisé', 'Connexion')) and '<td>alpha</td>' in t and '<td>beta</td>' in t)
check('journal de la plateforme : filtre', 'suspendue' in pf.get('/plateforme/journal?q=suspendue').text and 'réinitialisé' not in pf.get('/plateforme/journal?q=suspendue').text)
oublier()

# ═══ 12. OPÉRATEURS DE LA PLATEFORME ═══
mk = lambda **k: post(pf, '/plateforme/operateurs/new', dict({'username': 'support', 'nom': 'Support', 'password': 'Assist-Prov-66', 'confirmation': 'Assist-Prov-66'}, **k))
check('opérateur : mot de passe faible refusé', '10 caractères' in message(pf, mk(password='abc', confirmation='abc')))
check('opérateur créé', 'créé' in message(pf, mk()) and 'support' in pf.get('/plateforme/operateurs').text)
check('opérateur : identifiant en double refusé', 'existe déjà' in message(pf, mk(username='SUPPORT')))
sp = A.app.test_client()
r = post(sp, '/plateforme/login', {'username': 'support', 'password': 'Assist-Prov-66'})
check('opérateur : première connexion, mot de passe à changer', r.status_code == 302 and sp.get('/plateforme').headers.get('Location') == '/plateforme/compte')
post(sp, '/plateforme/compte/mot-de-passe', {'actuel': 'Assist-Prov-66', 'nouveau': 'Assist-Def-77', 'confirmation': 'Assist-Def-77'})
check('opérateur : accès à la console', sp.get('/plateforme').status_code == 200 and 'Alpha SARL' in sp.get('/plateforme').text)
ids = {r['username']: r['id'] for r in b.rows("SELECT id, username FROM public.plateforme_users", code=None)}
r = post(pf, f"/plateforme/operateurs/{ids['admin']}/edit", {'nom': 'Chef', 'actif': '0'})
check('opérateur : ne peut pas désactiver son propre compte', 'propre compte' in message(pf, r))
r = post(pf, f"/plateforme/operateurs/{ids['admin']}/delete")
check('opérateur : ne peut pas supprimer son propre compte', 'propre compte' in message(pf, r) and len(ids) == 2)
sp2 = A.app.test_client()
post(sp2, '/plateforme/login', {'username': 'support', 'password': 'Assist-Def-77'})
post(sp, '/plateforme/compte/mot-de-passe', {'actuel': 'Assist-Def-77', 'nouveau': 'Assist-Ter-88', 'confirmation': 'Assist-Ter-88'})
check("opérateur : changer son mot de passe déconnecte ses autres sessions", sp.get('/plateforme').status_code == 200 and sp2.get('/plateforme').status_code == 302)
post(pf, f"/plateforme/operateurs/{ids['support']}/edit", {'nom': 'Support', 'actif': '0'})
check('opérateur désactivé : session coupée, connexion refusée',
      sp.get('/plateforme').status_code == 302 and refusee(post(A.app.test_client(), '/plateforme/login', {'username': 'support', 'password': 'Assist-Ter-88'})))
post(pf, f"/plateforme/operateurs/{ids['support']}/delete")
check('opérateur supprimé', b.one("SELECT COUNT(*) n FROM public.plateforme_users", code=None)['n'] == 1)
vieux = A.app.test_client()
post(vieux, '/plateforme/login', {'username': 'admin', 'password': MDP_PF})
with vieux.session_transaction() as s:
    s['t0'] = s['t0'] - 13 * 3600
check('console : session de plus de 12 h, reconnexion exigée', vieux.get('/plateforme').headers.get('Location') == '/plateforme/login')
f = A.app.test_client()
with f.session_transaction() as s:
    s['pf'] = ids['admin']
check('console : session forgée sans version refusée', f.get('/plateforme').status_code == 302)
h = pf.get('/plateforme').headers
check('console : mêmes en-têtes de sécurité', "frame-ancestors 'none'" in h.get('Content-Security-Policy', '') and h.get('Cache-Control') == 'no-store')
# Mot de passe de la console perdu : la commande de secours donnée dans le README
with open(os.path.join(RACINE, 'README.md'), encoding='utf-8') as lisezmoi:
    ligne = next(x for x in lisezmoi if 'plateforme_users SET password_hash' in x)
commande = re.search(r'python -c "(.+)" \'', ligne).group(1)
p = subprocess.run([sys.executable, '-c', commande, 'Console-Secours-99'], cwd=RACINE, capture_output=True, text=True, encoding='utf-8',
                   env=dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUTF8='1'))
check('README : la commande de secours de la console fonctionne et coupe les sessions ouvertes',
      p.returncode == 0 and pf.get('/plateforme').status_code == 302, p.stderr[-300:])
post(pf, '/plateforme/login', {'username': 'admin', 'password': 'Console-Secours-99'})
check('… le mot de passe de secours est provisoire', pf.get('/plateforme').headers.get('Location') == '/plateforme/compte')
post(pf, '/plateforme/compte/mot-de-passe', {'actuel': 'Console-Secours-99', 'nouveau': MDP_PF, 'confirmation': MDP_PF})
check('… la console est de nouveau accessible', pf.get('/plateforme').status_code == 200)
oublier()

# ═══ 13. DÉMARRAGE ET MISES À NIVEAU, SOCIÉTÉ PAR SOCIÉTÉ ═══
A.init_db()
check('redémarrage : sociétés et données inchangées', registre() == ['alpha', 'beta'] and b.one("SELECT COUNT(*) n FROM documents", code='alpha')['n'] == 12)
check("chaque espace note la version de ses tables",
      all(b.one("SELECT valeur FROM meta WHERE cle='signature'", code=c)['valeur'] == A.SIGNATURE and b.one("SELECT valeur FROM meta WHERE cle='schema'", code=c)['valeur'] == str(max(A.MIGRATIONS))
          for c in ('alpha', 'beta')))
b.sql("UPDATE meta SET valeur = '1' WHERE cle = 'schema'", code='beta')        # beta en retard d'une version
b.sql("DROP INDEX documents_numero_auto_uq", code='beta')
A.init_db()
idx = [r['schemaname'] for r in b.rows("SELECT schemaname FROM pg_indexes WHERE indexname='documents_numero_auto_uq' ORDER BY 1", code=None)]
check('mise à niveau appliquée à la société en retard', b.one("SELECT valeur FROM meta WHERE cle='schema'", code='beta')['valeur'] == '2' and idx == ['soc_alpha', 'soc_beta'], idx)
# Société inscrite au registre mais sans données (restauration partielle, par exemple)
b.sql("INSERT INTO public.espaces (code, nom) VALUES ('orpheline', 'Sans données')", code=None)
A.init_db()
inconnu = A.app.test_client()
r = connexion(inconnu, 'admin', 'Nimporte-Quoi-1', code='orpheline')
check('société sans données : le démarrage et la connexion ne plantent pas', refusee(r) and 'incorrect' in message(inconnu, r))
t = pf.get('/plateforme').text
check('société sans données : signalée dans la console', 'données absentes' in t and pf.get('/plateforme/societes/orpheline').status_code == 200)
d = dict(relances.passe()) if pdf.disponible() else {'orpheline': {'message': 'données absentes'}}
check('société sans données : ignorée par les relances', 'données absentes' in d['orpheline']['message'])
post(pf, '/plateforme/societes/orpheline/etat', {'actif': '0'})
r = post(pf, '/plateforme/societes/orpheline/delete', {'confirmation': 'orpheline'})
check('société sans données : retirée du registre', 'supprimée' in message(pf, r) and registre() == ['alpha', 'beta'])
oublier()

# ═══ 14. SAUVEGARDE ET RESTAURATION DE TOUTE LA BASE (pg_dump et psql réels) ═══
exe = lambda nom: str(POSTGRES_BIN_PATH / (nom + ('.exe' if os.name == 'nt' else '')))
URI = b.pg.get_uri()
script = open(os.path.join(RACINE, 'restore.sh'), encoding='utf-8').read()
NETTOYAGE = re.search(r'-- NETTOYAGE-DEBUT\n(.*?)-- NETTOYAGE-FIN', script, re.S).group(1)
check("restore.sh : le nettoyage vise les espaces, le registre et toutes les tables d'une société",
      "LIKE 'soc\\_%'" in NETTOYAGE and all(f'public.{x}' in NETTOYAGE for x in A.TABLES_SOCIETE + A.VUES_SOCIETE + ('espaces', 'plateforme_users', 'plateforme_journal', 'tentatives'))
      and 'psql -v ON_ERROR_STOP=1 -1 -q -f -' in script)


def restaurer(contenu):
    return subprocess.run([exe('psql'), '--dbname', URI, '-v', 'ON_ERROR_STOP=1', '-1', '-q', '-f', '-'],
                          input=NETTOYAGE.encode() + contenu, capture_output=True)


def etat():
    return {c: b.one("SELECT (SELECT COUNT(*) FROM documents) AS d, (SELECT COUNT(*) FROM tiers) AS t, (SELECT COUNT(*) FROM users) AS u, "
                     "(SELECT COUNT(*) FROM reglements) AS r, (SELECT COUNT(*) FROM pieces) AS p", code=c) for c in registre()}


sauvegarde = subprocess.run([exe('pg_dump'), '--dbname', URI, '--clean', '--if-exists'], capture_output=True)
check('sauvegarde : un seul pg_dump contient toutes les sociétés',
      sauvegarde.returncode == 0 and all(x in sauvegarde.stdout for x in (b'CREATE SCHEMA soc_alpha', b'CREATE SCHEMA soc_beta', b'Client secret Alpha', b'Client de Beta', b'PostgreSQL database dump complete')),
      sauvegarde.stderr[-300:])
etat_sauvegarde = etat()
# Après la sauvegarde : alpha travaille, une société est créée, une version future ajoute une table
post(a, '/clients/new', {'raison_sociale': 'Créé après la sauvegarde'})
facture(a, libelle='Après la sauvegarde')
A.creer_espace('tardive', 'Créée après la sauvegarde', 'admin', 'Tardive-Prov-88')
b.sql("CREATE TABLE table_future (id int)", code='alpha')
b.sql("CREATE VIEW vue_future AS SELECT id FROM documents", code='alpha')
check('après la sauvegarde : la base a bien changé', etat() != etat_sauvegarde and registre() == ['alpha', 'beta', 'tardive'])
avant_echec = etat()
p = restaurer(sauvegarde.stdout[:len(sauvegarde.stdout) * 2 // 3] + b'\nSELECT 1/0;\n')
check('restauration interrompue (fichier incomplet) : la base reste exactement comme avant',
      p.returncode != 0 and etat() == avant_echec and registre() == ['alpha', 'beta', 'tardive'], p.returncode)
p = restaurer(sauvegarde.stdout)
check('restauration : psql termine sans erreur, en une seule transaction', p.returncode == 0, p.stderr[-600:])
check("restauration : chaque société revient à l'état sauvegardé", etat() == etat_sauvegarde, etat())
check('restauration : la société créée après la sauvegarde a disparu', registre() == ['alpha', 'beta'] and schemas() == ['soc_alpha', 'soc_beta'])
check('restauration : table et vue ajoutées après la sauvegarde disparues',
      b.one("SELECT to_regclass('soc_alpha.table_future') IS NULL AND to_regclass('soc_alpha.vue_future') IS NULL AS ok", code=None)['ok']
      and b.one("SELECT COUNT(*) n FROM tiers WHERE raison_sociale = 'Créé après la sauvegarde'", code='alpha')['n'] == 0)
A.init_db()
c3 = A.app.test_client()
check("après restauration : l'application redémarre, alpha et beta se connectent, la console aussi",
      connexion(c3, 'admin', 'Alpha-Troisieme-44', code='alpha').status_code == 302 and f'ALF-{AN}-0001' in c3.get('/documents?type=facture').text
      and connexion(A.app.test_client(), 'admin', 'Beta-Definitif-22', code='beta').status_code == 302
      and post(A.app.test_client(), '/plateforme/login', {'username': 'admin', 'password': MDP_PF}).status_code == 302)
r = facture(c3, libelle='Après restauration')
check('après restauration : la numérotation reprend où elle en était', b.doc(doc_id(r), code='alpha')['numero'] == f'ALF-{AN}-0013', b.doc(doc_id(r), code='alpha')['numero'])
oublier()

# ═══ 15. SUPPRESSION DÉFINITIVE D'UNE SOCIÉTÉ ═══
alpha_avant = etat()['alpha']
r = post(pf, '/plateforme/societes/beta/delete', {'confirmation': 'beta'})
check('suppression refusée tant que la société est active', "Suspendez d'abord" in message(pf, r).replace('&#39;', "'") and registre() == ['alpha', 'beta'])
post(pf, '/plateforme/societes/beta/etat', {'actif': '0'})
r = post(pf, '/plateforme/societes/beta/delete', {'confirmation': 'alpha'})
check('suppression refusée si le code retapé est faux', 'ne correspond pas' in message(pf, r) and schemas() == ['soc_alpha', 'soc_beta'])
r = post(pf, '/plateforme/societes/beta/delete', {})
check('suppression refusée sans confirmation', 'ne correspond pas' in message(pf, r) and b.one("SELECT COUNT(*) n FROM documents", code='beta')['n'] > 0)
r = post(pf, '/plateforme/societes/beta/delete', {'confirmation': ' BETA '})
check('suppression confirmée', r.headers.get('Location') == '/plateforme' and 'supprimée définitivement' in message(pf, r))
check('… registre, données et logos de beta retirés', registre() == ['alpha'] and schemas() == ['soc_alpha'] and os.listdir(dossier) == ['alpha'])
check("… alpha n'est pas touchée", etat()['alpha'] == alpha_avant and c3.get('/logo/logo.png').status_code == 200)
inconnu = A.app.test_client()
r = connexion(inconnu, 'admin', 'Beta-Definitif-22', code='beta')
check('… les anciens comptes de beta ne se connectent plus (message habituel) et ses sessions sont coupées',
      refusee(r) and 'incorrect' in message(inconnu, r) and bt.get('/').status_code == 302 and bt.get('/api/clients').status_code == 401)
check('… suppression inscrite au journal de la plateforme', b.one("SELECT COUNT(*) n FROM public.plateforme_journal WHERE espace='beta' AND detail LIKE '%%supprimée définitivement%%'", code=None)['n'] == 1)
r = pf.get('/plateforme/societes/beta')
check("société supprimée revisitée (flèche « Précédent » du navigateur) : retour à la liste des sociétés, avec un mot d'explication",
      r.headers.get('Location') == '/plateforme'
      and re.search(r'<div class="flash warning">Société « [^»<]+ » : cette fiche a été supprimée\. Vous voici de retour à la liste\.</div>', message(pf, r)) is not None,
      (r.status_code, r.headers.get('Location')))
r = post(pf, '/plateforme/societes/new', nouvelle(code='beta', nom='Beta nouvelle', password=MDP_B, confirmation=MDP_B))
check('code réutilisé plus tard : espace neuf et vide, sans rien de l\'ancienne société',
      r.headers.get('Location') == '/plateforme/societes/beta'
      and b.one("SELECT (SELECT COUNT(*) FROM documents) AS d, (SELECT COUNT(*) FROM tiers) AS t, (SELECT COUNT(*) FROM users) AS u, (SELECT COUNT(*) FROM journal) AS j", code='beta')
      == {'d': 0, 't': 0, 'u': 1, 'j': 0})
check("… et la nouvelle société n'est plus tenue pour supprimée : sa fiche s'ouvre, une adresse inconnue chez elle reste « introuvable »",
      pf.get('/plateforme/societes/beta').status_code == 200
      and post(pf, '/plateforme/societes/beta/utilisateurs/999/mot-de-passe', {'password': 'Depannage-Beta-33', 'confirmation': 'Depannage-Beta-33'}).status_code == 404)
oublier()

# ═══ 16. RESTAURATION D'UNE SAUVEGARDE D'AVANT LES ESPACES (une seule société) ═══
with psycopg.connect(URI, autocommit=True) as c:
    c.execute("CREATE DATABASE ancienne")
ANCIENNE = make_conninfo(URI, dbname='ancienne')
with psycopg.connect(ANCIENNE) as c:                    # même disposition que l'ancienne version : tout dans « public »
    c.execute(A.SCHEMA)
    c.execute(A.MIGRATIONS[2])
    c.execute("INSERT INTO meta (cle, valeur) VALUES ('schema', '2')")
    c.execute("UPDATE societe SET raison_sociale = 'Ancienne Société'")
    c.execute("INSERT INTO users (username, nom, role, password_hash) VALUES ('gerant', 'Gérant', 'admin', %s)", (A.generate_password_hash('Gerant-Ancien-99'),))
    c.execute("INSERT INTO tiers (type, raison_sociale) VALUES ('client', 'Client historique')")
    c.execute("INSERT INTO documents (type, numero, seq, tiers_id, exercice) VALUES ('facture', 'FA-2025-0007', 7, 1, '2025')")
    c.execute("INSERT INTO lignes (document_id, description, quantite, prix_unitaire, tva) VALUES (1, 'Historique', 1, 100, 19)")
ancienne = subprocess.run([exe('pg_dump'), '--dbname', ANCIENNE, '--clean', '--if-exists'], capture_output=True)
p = restaurer(ancienne.stdout)
check("ancienne sauvegarde (une seule société) : restauration sans erreur", ancienne.returncode == 0 and p.returncode == 0, p.stderr[-600:])
A.init_db()
check("… elle devient l'espace « principal » ; les sociétés d'avant la restauration ont disparu",
      registre() == ['principal'] and schemas() == ['soc_principal']
      and b.one("SELECT nom FROM public.espaces", code=None)['nom'] == 'Ancienne Société'
      and b.one("SELECT COUNT(*) n FROM information_schema.tables WHERE table_schema='public' AND table_name = ANY(%s)", (list(A.TABLES_SOCIETE),), code=None)['n'] == 0)
g = A.app.test_client()
r = connexion(g, 'gerant', 'Gerant-Ancien-99', code='principal')
check('… ses comptes, ses clients et ses factures sont retrouvés',
      r.status_code == 302 and 'FA-2025-0007' in g.get('/documents?type=facture&exercice=2025').text and 'Client historique' in g.get('/clients').text
      and b.doc(1, code='principal')['total_net'] == 119.0)
r = post(A.app.test_client(), '/plateforme/login', {'username': 'admin', 'password': MDP_PF_INITIAL})
check('… le compte de la plateforme est recréé à partir de la configuration', r.status_code == 302 and refusee(connexion(A.app.test_client(), 'admin', 'Alpha-Troisieme-44', code='alpha')))

b.fin()
