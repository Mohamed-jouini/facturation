"""Test des comptes multiples et des rôles sur un PostgreSQL temporaire.

La base de départ est celle d'avant les espaces (une seule société, tables dans « public ») :
la mise à niveau doit la reprendre telle quelle dans l'espace de la société « principal ».
"""
import io, os, sys, shutil, tempfile
import pgserver

APP_DIR = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
tmp = tempfile.mkdtemp(prefix='pgusr_')
pg = pgserver.get_server(tmp, cleanup_mode='stop')
logos = tempfile.mkdtemp(prefix='logos_')
os.environ.update(TRUSTED_HOSTS='facturna.test', DATABASE_URL=pg.get_uri(), ADMIN_USER='admin', ADMIN_PASSWORD='Admin-Test-1234',
                  SECRET_KEY='t', SKIP_INIT_DB='1', LOGO_DIR=logos)
sys.path.insert(0, APP_DIR)
import app as A

# Base « ancienne » : table users sans les colonnes de rôle -> la mise à niveau doit la compléter
with A.connect() as c:
    c.execute("CREATE TABLE users (id SERIAL PRIMARY KEY, username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now())")
    c.execute("INSERT INTO users (username, password_hash) VALUES ('admin', %s)", (A.generate_password_hash('Admin-Test-1234'),))
with open(os.path.join(logos, 'logo.png'), 'wb') as _f:      # logo de l'ancienne installation, à la racine du dossier
    _f.write(b'\x89PNG\r\n\x1a\n' + b'ancien logo')
A.init_db(); A.init_db()

H = {'Origin': 'http://localhost'}
SOC, SCH = 'principal', 'soc_principal'       # espace où l'ancienne base a été reprise
fails = []
def check(name, cond, info=''):
    print(('OK   ' if cond else 'FAIL ') + name + (f'   [{info}]' if not cond else ''))
    if not cond: fails.append(name)
def one(q, p=()):
    with A.connect(SCH) as c: return c.execute(q, p).fetchone()
def client(user, pwd):
    c = A.app.test_client()
    r = c.post('/login', data={'societe': SOC, 'username': user, 'password': pwd}, headers=H)
    return c, r
def post(c, url, data=None):
    return c.post(url, data=data or {}, headers=H, follow_redirects=False)
def flash_de(c, r):
    return c.get(r.headers['Location']).text if r.status_code in (302, 303) else r.text

with A.connect() as _c:
    registre = _c.execute("SELECT code, actif FROM public.espaces").fetchall()
    restes = _c.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public' AND table_name = ANY(%s)", (list(A.TABLES_SOCIETE),)).fetchall()
check("reprise : l'ancienne base devient l'espace « principal » (2e démarrage sans effet)", registre == [{'code': SOC, 'actif': True}], registre)
check('reprise : plus aucune table de société dans « public »', restes == [], restes)
check('mise à niveau : ancien compte devenu admin actif', one("SELECT role, actif FROM users WHERE username='admin'") == {'role': 'admin', 'actif': True})
check("reprise : une seule société, son code est proposé d'office sur la page de connexion",
      'name="societe" value="principal"' in A.app.test_client().get('/login').text)
adm, r = client('ADMIN', 'Admin-Test-1234')
check('connexion admin (identifiant insensible à la casse)', r.status_code == 302)
check("reprise : le logo de l'ancienne installation suit la société dans son dossier",
      os.listdir(logos) == [SOC] and adm.get('/logo/logo.png').data.endswith(b'ancien logo'), os.listdir(logos))
r = adm.get('/utilisateurs'); check('page utilisateurs', r.status_code == 200 and 'Nouvel utilisateur' in r.text, r.status_code)
check('menu admin complet', all(x in r.text for x in ('/utilisateurs', '/parametres', '/exercices')))

# ── Création ──
mk = lambda **k: post(adm, '/utilisateurs/new', dict({'nom': '', 'role': 'utilisateur', 'password': 'Motdepasse-1', 'confirmation': 'Motdepasse-1'}, **k))
r = mk(username='sami', nom='Sami Comptable'); check('création utilisateur', 'créé' in flash_de(adm, r))
r = mk(username='Sami'); check('doublon refusé (casse ignorée)', 'existe déjà' in flash_de(adm, r))
r = mk(username='x y'); check('identifiant invalide refusé', 'identifiant doit' in flash_de(adm, r))
r = mk(username='court', password='abc', confirmation='abc'); check('mot de passe trop court refusé', '10 caractères' in flash_de(adm, r))
r = mk(username='diff', confirmation='Autre-chose-1'); check('confirmation différente refusée', 'ne correspond pas' in flash_de(adm, r))
r = mk(username='pirate', role='superadmin'); check('rôle inconnu refusé', 'Rôle inconnu' in flash_de(adm, r))
mk(username='lina', role='lecture', nom='Lina')
check('3 comptes en base', one("SELECT COUNT(*) n FROM users")['n'] == 3)
check('comptes créés avec mot de passe provisoire', one("SELECT COUNT(*) n FROM users WHERE doit_changer")['n'] == 2)
with A.connect(SCH) as _c: _c.execute("UPDATE users SET doit_changer = FALSE")
uid = {r['username']: r['id'] for r in A.connect(SCH).execute("SELECT id, username FROM users").fetchall()}

# données de travail
post(adm, '/clients/new', {'raison_sociale': 'Client A'})
post(adm, '/exercices/new', {'annee': '2026', 'actif': 'on'})

# ── Rôle utilisateur ──
usr, r = client('sami', 'Motdepasse-1'); check('connexion utilisateur', r.status_code == 302)
r = usr.get('/'); check('menu utilisateur sans admin', r.status_code == 200 and '/utilisateurs' not in r.text and '/parametres"' not in r.text and 'Sami Comptable' in r.text)
r = post(usr, '/documents/new', {'type': 'facture', 'client_id': '1', 'exercice': '2026', 'date_doc': '2026-06-01', 'desc_0': 'X', 'qte_0': '1', 'pu_0': '100', 'tva_0': '19'})
check('utilisateur : crée une facture', r.status_code == 302 and '/documents/' in r.headers['Location'])
for u in ('/utilisateurs', '/parametres', '/exercices'):
    r = usr.get(u); check(f'utilisateur : {u} interdit', r.status_code == 302 and r.headers['Location'] == '/' and 'réservée aux administrateurs' in usr.get('/').text)
post(usr, '/utilisateurs/new', {'username': 'intrus', 'role': 'admin', 'password': 'Motdepasse-1', 'confirmation': 'Motdepasse-1'})
post(usr, f"/utilisateurs/{uid['sami']}/edit", {'role': 'admin', 'actif': '1'})
post(usr, f"/utilisateurs/{uid['admin']}/mot-de-passe", {'password': 'Pirate-12345', 'confirmation': 'Pirate-12345'})
post(usr, f"/utilisateurs/{uid['admin']}/delete")
post(usr, '/parametres', {'raison_sociale': 'PIRATE'})
post(usr, '/exercices/new', {'annee': '2030'})
check('utilisateur : aucune élévation de droits', one("SELECT COUNT(*) n FROM users")['n'] == 3 and one("SELECT role FROM users WHERE username='sami'")['role'] == 'utilisateur'
      and one("SELECT raison_sociale r FROM societe")['r'] == '' and one("SELECT COUNT(*) n FROM exercices")['n'] == 1)
check('mot de passe admin intact', client('admin', 'Admin-Test-1234')[1].status_code == 302)
check('page Mon compte', usr.get('/compte').status_code == 200)
post(usr, '/compte/mot-de-passe', {'actuel': 'Motdepasse-1', 'nouveau': 'Nouveau-Code-77', 'confirmation': 'Nouveau-Code-77'})
check('utilisateur : change son mot de passe', client('sami', 'Nouveau-Code-77')[1].status_code == 302 and client('sami', 'Motdepasse-1')[1].status_code == 303)

# ── Lecture seule ──
lec, r = client('lina', 'Motdepasse-1'); check('connexion lecture seule', r.status_code == 302)
for u in ('/', '/documents?type=facture', '/documents/1', '/documents/1/pdf', '/clients', '/tva', '/compte'):
    check(f'lecture : consulte {u}', lec.get(u).status_code == 200)
check('lecture : mention dans le menu', 'lecture seule' in lec.get('/').text)
# Téléphone : le raccourci « nouvelle facture » de la barre du haut n'est proposé qu'à qui peut en créer
check('lecture : pas de raccourci « nouvelle facture », mais le bouton du menu',
      'class="plus"' not in lec.get('/').text and 'class="burger"' in lec.get('/').text and 'class="plus"' in usr.get('/').text)
post(lec, '/documents/new', {'type': 'facture', 'client_id': '1', 'exercice': '2026', 'desc_0': 'Y', 'qte_0': '1', 'pu_0': '1', 'tva_0': '19'})
post(lec, '/documents/1/delete'); post(lec, '/documents/1/annuler', {'annuler': '1'}); post(lec, '/documents/1/reglements', {'montant': '5', 'mode': 'especes'}); post(lec, '/clients/new', {'raison_sociale': 'Z'})
r = post(lec, '/clients/1/delete')
check('lecture : toute modification refusée', one("SELECT COUNT(*) n FROM documents")['n'] == 1 and one("SELECT statut s FROM documents")['s'] == 'en_cours'
      and one("SELECT COUNT(*) n FROM tiers")['n'] == 1 and 'lecture seule : modification refusée' in flash_de(lec, r))
post(lec, '/compte/mot-de-passe', {'actuel': 'Motdepasse-1', 'nouveau': 'Autre-Code-88', 'confirmation': 'Autre-Code-88'})
check('lecture : peut changer son mot de passe', client('lina', 'Autre-Code-88')[1].status_code == 302)

# ── Administration des comptes ──
r = post(adm, f"/utilisateurs/{uid['admin']}/edit", {'role': 'utilisateur', 'actif': '1'}); check('admin ne peut pas se rétrograder', 'propres droits' in flash_de(adm, r))
r = post(adm, f"/utilisateurs/{uid['admin']}/edit", {'role': 'admin', 'actif': '0'}); check('admin ne peut pas se désactiver', 'propres droits' in flash_de(adm, r))
r = post(adm, f"/utilisateurs/{uid['admin']}/delete"); check('admin ne peut pas se supprimer', 'propre compte' in flash_de(adm, r) and one("SELECT COUNT(*) n FROM users WHERE role='admin' AND actif")['n'] == 1)
post(adm, f"/utilisateurs/{uid['lina']}/edit", {'nom': 'Lina', 'role': 'utilisateur', 'actif': '1'})
r = post(lec, '/clients/new', {'raison_sociale': 'Client de Lina'})
check('changement de rôle immédiat (session en cours)', one("SELECT COUNT(*) n FROM tiers")['n'] == 2)
post(adm, f"/utilisateurs/{uid['sami']}/edit", {'nom': 'Sami', 'role': 'utilisateur', 'actif': '0'})
r = usr.get('/'); check('désactivation : session coupée', r.status_code == 302 and '/login' in r.headers['Location'])
check('désactivation : connexion refusée', client('sami', 'Nouveau-Code-77')[1].status_code == 303)
check('api coupée aussi', usr.get('/api/clients').status_code == 401)
post(adm, f"/utilisateurs/{uid['sami']}/edit", {'nom': 'Sami', 'role': 'utilisateur', 'actif': '1'})
post(adm, f"/utilisateurs/{uid['sami']}/mot-de-passe", {'password': 'Reinit-Code-99', 'confirmation': 'Reinit-Code-99'})
check('réactivation + réinitialisation du mot de passe', client('sami', 'Reinit-Code-99')[1].status_code == 302)
post(adm, f"/utilisateurs/{uid['lina']}/delete")
check('suppression : compte et session supprimés', one("SELECT COUNT(*) n FROM users")['n'] == 2 and lec.get('/').status_code == 302)
check('page paramètres sans bloc mot de passe', 'compte/mot-de-passe' not in adm.get('/parametres').text and adm.get('/parametres').status_code == 200)

exec(io.open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'test_securite_suite.py'), encoding='utf-8').read())

print('\nÉCHECS :', fails if fails else 'aucun')
pg.cleanup(); shutil.rmtree(tmp, ignore_errors=True); shutil.rmtree(logos, ignore_errors=True)
sys.exit(1 if fails else 0)
