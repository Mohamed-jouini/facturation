"""Outils communs aux tests : PostgreSQL temporaire, client connecté, compteur de contrôles.

Les tests tournent sur un vrai PostgreSQL jetable (paquet pgserver) : rien n'est installé sur la
machine et aucune base existante n'est touchée.
"""
import os
import re
import shutil
import sys
import tempfile

import pgserver

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ORIGINE = {'Origin': 'http://localhost'}        # exigée par la protection CSRF
CODE = 'test'                                   # code de la société créée pour les tests
MDP_INITIAL = 'Test-Pass-1234'                  # mot de passe provisoire de son administrateur
MDP = 'Premier-Code-2026'
MDP_PF_INITIAL = 'Console-Pass-1234'            # compte de la plateforme (ADMIN_PASSWORD)
MDP_PF = 'Console-Code-2026'


class Banc:
    """Démarre une base vide, charge l'application, crée une société de test et compte les contrôles."""

    def __init__(self, societe=True, **env):
        self.dossier = tempfile.mkdtemp(prefix='facturna-test-')
        self.pg = pgserver.get_server(os.path.join(self.dossier, 'pg'), cleanup_mode='stop')
        os.environ.update({'DATABASE_URL': self.pg.get_uri(), 'ADMIN_USER': 'admin',
                           'ADMIN_PASSWORD': MDP_PF_INITIAL, 'SECRET_KEY': 'test',
                           'LOGO_DIR': os.path.join(self.dossier, 'logos'), 'SKIP_INIT_DB': '1'})
        os.environ.update(env)
        sys.path.insert(0, RACINE)
        import app
        self.A = app
        app.init_db()
        self.code, self.schema = CODE, app.PREFIXE_SCHEMA + CODE
        if societe:
            app.creer_espace(CODE, 'Société de test', 'admin', MDP_INITIAL)
        self.echecs, self.nb = [], 0

    # ── contrôles ──
    def check(self, nom, cond, info=''):
        self.nb += 1
        print(('OK   ' if cond else 'FAIL ') + nom + (f'   [{info}]' if info != '' and not cond else ''))
        if not cond:
            self.echecs.append(nom)

    def fin(self):
        print(f'\n{self.nb} contrôles — ÉCHECS :', self.echecs if self.echecs else 'aucun')
        self.pg.cleanup()
        shutil.rmtree(self.dossier, ignore_errors=True)
        sys.exit(1 if self.echecs else 0)

    # ── accès à la base, hors de l'application (par défaut : l'espace de la société de test) ──
    def one(self, sql, params=(), code=CODE):
        with self.A.connect(code and self.A.PREFIXE_SCHEMA + code) as c:
            return c.execute(sql, params).fetchone()

    def rows(self, sql, params=(), code=CODE):
        with self.A.connect(code and self.A.PREFIXE_SCHEMA + code) as c:
            return c.execute(sql, params).fetchall()

    def sql(self, sql, params=(), code=CODE):
        with self.A.connect(code and self.A.PREFIXE_SCHEMA + code) as c:
            c.execute(sql, params)

    def doc(self, did, code=CODE):
        return self.one(self.A.DOC_SELECT + " WHERE d.id=%s", (did,), code=code)

    # ── clients HTTP ──
    def client(self, user='admin', pwd=MDP, code=CODE):
        c = self.A.app.test_client()
        c.post('/login', data={'societe': code, 'username': user, 'password': pwd}, headers=ORIGINE)
        return c

    def admin(self, code=CODE, initial=MDP_INITIAL):
        """Client connecté en administrateur de la société, mot de passe initial déjà remplacé."""
        c = self.client('admin', initial, code)
        c.post('/compte/mot-de-passe', data={'actuel': initial, 'nouveau': MDP, 'confirmation': MDP},
               headers=ORIGINE)
        return c

    def plateforme(self):
        """Client connecté à la console de la plateforme, mot de passe initial déjà remplacé."""
        c = self.A.app.test_client()
        c.post('/plateforme/login', data={'username': 'admin', 'password': MDP_PF_INITIAL}, headers=ORIGINE)
        c.post('/plateforme/compte/mot-de-passe',
               data={'actuel': MDP_PF_INITIAL, 'nouveau': MDP_PF, 'confirmation': MDP_PF}, headers=ORIGINE)
        return c

    def contexte(self, fonction, *args, code=CODE, **kw):
        """Appelle une fonction de l'application hors requête HTTP, dans l'espace d'une société,
        puis valide la transaction."""
        with self.A.app.test_request_context('/'):
            try:
                self.A.ouvrir_espace(code)
                res = fonction(*args, **kw)
                self.A.db().commit()
                return res
            finally:
                self.A._close(None)


def post(c, url, data=None, **kw):
    return c.post(url, data=data or {}, headers=ORIGINE, **kw)


def connexion(c, user, pwd, code=CODE, **autres):
    """Envoie le formulaire de connexion d'une société."""
    return post(c, '/login', dict({'societe': code, 'username': user, 'password': pwd}, **autres))


def doc_id(resp):
    """Identifiant du document vers lequel la réponse redirige."""
    return int(re.search(r'/documents/(\d+)', resp.headers.get('Location', '')).group(1))


def message(c, resp):
    """Texte de la page vers laquelle la réponse redirige (pour lire le message affiché)."""
    return c.get(resp.headers['Location']).text if resp.status_code == 302 else resp.text
