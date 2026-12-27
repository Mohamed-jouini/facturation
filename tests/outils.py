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


def refusee(reponse):
    """Connexion refusée : le navigateur est renvoyé (réponse 303) à la page de connexion, qui dit pourquoi — jamais
    une page en réponse directe à l'envoi du formulaire. Une connexion acceptée renvoie, elle, dans le logiciel (302)."""
    return (reponse.status_code == 303
            and reponse.headers.get('Location', '').split('?')[0] in ('/login', '/plateforme/login'))


def _filtrer(filtre, ligne, prec, pas):
    """Filtre d'une ligne PNG (0 à 4) tel que la norme le définit : chaque octet est noté par différence avec ses
    voisins. C'est l'opération que logo.py doit défaire ; le navigateur sert d'arbitre dans test_ecran.py."""
    sortie = bytearray(len(ligne))
    for i, v in enumerate(ligne):
        a = ligne[i - pas] if i >= pas else 0             # voisin de gauche
        b = prec[i]                                       # voisin du dessus
        c = prec[i - pas] if i >= pas else 0              # voisin du dessus à gauche
        if filtre == 0:
            p = 0
        elif filtre == 1:
            p = a
        elif filtre == 2:
            p = b
        elif filtre == 3:
            p = (a + b) // 2
        else:
            pp = a + b - c
            pa, pb, pc = abs(pp - a), abs(pp - b), abs(pp - c)
            p = a if pa <= pb and pa <= pc else b if pb <= pc else c
        sortie[i] = (v - p) & 255
    return bytes(sortie)


def png_essai(largeur, hauteur, genre, bits, lignes, filtres=(0,), palette=None, trns=None, entrelace=0):
    """Fichier PNG fabriqué à la main, pour essayer toutes les variantes sans bibliothèque d'images.
    genre : 0 gris, 2 couleurs, 3 palette, 4 gris + opacité, 6 couleurs + opacité ; bits : par valeur.
    lignes : les octets de chaque ligne, déjà rangés selon le genre ; filtres : celui de chaque ligne, repris en boucle."""
    import struct
    import zlib

    def bloc(nom, contenu):
        return struct.pack('>I', len(contenu)) + nom + contenu + struct.pack('>I', zlib.crc32(nom + contenu) & 0xFFFFFFFF)
    pas = max(1, {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[genre] * bits // 8)
    brut, prec = b'', bytes(len(lignes[0]))
    for i, ligne in enumerate(lignes):
        filtre = filtres[i % len(filtres)]
        brut += bytes([filtre]) + _filtrer(filtre, ligne, prec, pas)
        prec = ligne
    corps = bloc(b'IHDR', struct.pack('>IIBBBBB', largeur, hauteur, bits, genre, 0, 0, entrelace))
    if palette:
        corps += bloc(b'PLTE', palette)
    if trns:
        corps += bloc(b'tRNS', trns)
    return b'\x89PNG\r\n\x1a\n' + corps + bloc(b'IDAT', zlib.compress(brut)) + bloc(b'IEND', b'')


def motif(n, graine=0):
    """n octets d'apparence quelconque, toujours les mêmes pour une graine donnée."""
    return bytes((i * 37 + (i // 7) * 11 + (i * i) % 251 + graine * 53 + 5) % 256 for i in range(n))


class BoiteAuth:
    """Faux serveur d'envoi : garde les messages reçus et les identifiants présentés (en octets, tels que reçus)."""
    def __init__(self, compte, mdp):
        self.compte, self.mdp, self.recus, self.presentes = compte.encode('utf-8'), mdp.encode('utf-8'), [], []

    async def handle_DATA(self, serveur, session, enveloppe):
        self.recus.append(enveloppe)
        return '250 Message accepté'

    def __call__(self, serveur, session, enveloppe, methode, donnees):          # vérification du mot de passe
        from aiosmtpd.smtp import AuthResult, LoginPassword
        if not isinstance(donnees, LoginPassword):
            return AuthResult(success=False, handled=False)
        self.presentes.append((methode, donnees.login, donnees.password))
        # handled=False : en cas d'échec, aiosmtpd répond lui-même « 535 » (sinon il ne répond rien et le client attend)
        return AuthResult(success=(donnees.login, donnees.password) == (self.compte, self.mdp), handled=False)


def serveur_auth(compte, mdp, **options):
    """Démarre un faux serveur d'envoi qui exige ce compte et ce mot de passe : (contrôleur, boîte, port)."""
    import socket
    from aiosmtpd.controller import Controller
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    boite = BoiteAuth(compte, mdp)
    ctl = Controller(boite, hostname='127.0.0.1', port=port, authenticator=boite, auth_require_tls=False, auth_required=True, **options)
    ctl.start()
    return ctl, boite, port


def doc_id(resp):
    """Identifiant du document vers lequel la réponse redirige."""
    return int(re.search(r'/documents/(\d+)', resp.headers.get('Location', '')).group(1))


def message(c, resp):
    """Texte de la page vers laquelle la réponse redirige (pour lire le message affiché)."""
    return c.get(resp.headers['Location']).text if resp.status_code in (302, 303) else resp.text


# ── Lecture d'un PDF au millimètre : taille de la feuille, surfaces peintes, textes ──
PT_MM = 25.4 / 72                 # un point de PDF, en millimètres
A4_MM = (210.0, 297.0)


def _apres(m, n):
    """Transformation m suivie de n (matrices de PDF, à six nombres)."""
    a, b, c, d, e, f = m
    A, B, C, D, E, F = n
    return [a * A + b * C, a * B + b * D, c * A + d * C, c * B + d * D, e * A + f * C + E, e * B + f * D + F]


def _point(m, x, y):
    return m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]


def _commun(a, b):
    """Partie commune de deux rectangles (x0, y0, x1, y1) ; a peut être None (pas de limite)."""
    return b if a is None else (max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]))


def taille_pdf(page):
    """Largeur et hauteur d'une page de PDF, en millimètres."""
    return float(page.mediabox.width) * PT_MM, float(page.mediabox.height) * PT_MM


def plages_pdf(page):
    """Surfaces peintes d'une page de PDF : [(couleur, gauche, haut, droite, bas)], en millimètres depuis le coin haut
    gauche de la feuille. couleur : (rouge, vert, bleu) de 0 à 255 ; None pour un dégradé ou une image.
    Chaque surface est réduite à ce que laissent voir les découpes en vigueur (opérateur W), puis à son rectangle
    englobant : assez pour savoir jusqu'où va une bande de couleur."""
    from pypdf.generic import ContentStream
    gauche, sommet = float(page.mediabox.left), float(page.mediabox.top)
    sortie = []

    def noter(couleur, pts, decoupe):
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        x0, y0, x1, y1 = _commun(decoupe, (min(xs), min(ys), max(xs), max(ys)))
        if x1 > x0 and y1 > y0:
            sortie.append((couleur, (x0 - gauche) * PT_MM, (sommet - y1) * PT_MM, (x1 - gauche) * PT_MM, (sommet - y0) * PT_MM))

    def lire(flux, ressources, ctm, decoupe):
        pile, couleur, pts, a_decouper = [], (0, 0, 0), [], False
        for operandes, op in ContentStream(flux, page.pdf).operations:
            if op == b'q':
                pile.append((ctm, couleur, decoupe))
            elif op == b'Q' and pile:
                ctm, couleur, decoupe = pile.pop()
            elif op == b'cm':
                ctm = _apres([float(v) for v in operandes], ctm)
            elif op == b'rg':
                couleur = tuple(round(float(v) * 255) for v in operandes)
            elif op == b'g':
                couleur = (round(float(operandes[0]) * 255),) * 3
            elif op in (b'scn', b'sc'):               # motif (dégradé) ou couleur dans un autre espace
                couleur = (tuple(round(float(v) * 255) for v in operandes)
                           if len(operandes) == 3 and not str(operandes[-1]).startswith('/') else None)
            elif op == b're':
                x, y, l, h = (float(v) for v in operandes)
                pts += [_point(ctm, x, y), _point(ctm, x + l, y), _point(ctm, x, y + h), _point(ctm, x + l, y + h)]
            elif op in (b'm', b'l'):
                pts.append(_point(ctm, float(operandes[0]), float(operandes[1])))
            elif op == b'c':
                v = [float(x) for x in operandes]
                pts += [_point(ctm, v[0], v[1]), _point(ctm, v[2], v[3]), _point(ctm, v[4], v[5])]
            elif op in (b'W', b'W*'):
                a_decouper = True
            elif op in (b'f', b'f*', b'F', b'B', b'B*', b'b', b'b*', b'n', b'S', b's'):
                if pts and op not in (b'n', b'S', b's'):
                    noter(couleur, pts, decoupe)
                if pts and a_decouper:
                    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
                    decoupe = _commun(decoupe, (min(xs), min(ys), max(xs), max(ys)))
                pts, a_decouper = [], False
            elif op == b'Do':
                x = ressources.get('/XObject', {}).get(operandes[0])
                x = x.get_object() if x is not None else None
                if x is not None and x.get('/Subtype') == '/Form':
                    lire(x, x.get('/Resources', ressources), _apres([float(v) for v in x.get('/Matrix', [1, 0, 0, 1, 0, 0])], ctm), decoupe)
                elif x is not None:
                    noter(None, [_point(ctm, 0, 0), _point(ctm, 1, 0), _point(ctm, 0, 1), _point(ctm, 1, 1)], decoupe)

    lire(page.get_contents(), page.get('/Resources', {}), [1, 0, 0, 1, 0, 0], None)
    return sortie


def textes_pdf(page):
    """Textes d'une page de PDF : [(texte, x, y)], en millimètres depuis le coin haut gauche (y : ligne d'écriture)."""
    gauche, sommet = float(page.mediabox.left), float(page.mediabox.top)
    sortie = []

    def visiteur(texte, cm, tm, police, taille):
        if texte.strip():
            x, y = _point(_apres(tm, cm), 0, 0)
            sortie.append((texte.strip(), (x - gauche) * PT_MM, (sommet - y) * PT_MM))
    page.extract_text(visitor_text=visiteur)
    return sortie


def bande_pdf(page, couleur, haut_mini=None, haut_maxi=None):
    """Rectangle englobant (gauche, haut, droite, bas) des larges surfaces d'une couleur donnée, dans une tranche de
    la page (entre deux hauteurs, en millimètres) ; None s'il n'y en a pas. « Large » : plus de 150 mm."""
    trouvees = [p for p in plages_pdf(page) if p[0] == couleur and p[3] - p[1] > 150
                and (haut_mini is None or p[2] >= haut_mini) and (haut_maxi is None or p[2] <= haut_maxi)]
    if not trouvees:
        return None
    return (min(p[1] for p in trouvees), min(p[2] for p in trouvees), max(p[3] for p in trouvees), max(p[4] for p in trouvees))
