"""Lecture d'une facture scannée : du fichier (PDF, image, photo) à son texte.

- PDF produit par un logiciel (celui qu'un fournisseur envoie par e-mail) : le texte est dans le fichier ; pypdf le
  lit en gardant la mise en page, colonnes comprises.
- Image, photo, PDF sorti d'un scanner : les caractères sont reconnus par Tesseract (paquets tesseract-ocr et
  tesseract-ocr-fra de l'image Docker) ; les pages d'un PDF sont d'abord changées en images par pdftoppm
  (paquet poppler-utils). Rien ne sort du serveur.

Tout fichier reçu est tenu pour dangereux : chaque outil travaille dans un processus à part, limité dans le temps,
sans les secrets du serveur dans son environnement. Un fichier illisible, piégé ou trop long à lire donne
« lecture impossible » avec sa raison — jamais une page d'erreur : la saisie se fait alors à la main, le scan sous
les yeux (voir vues_scans.py).

Le texte rendu a une ligne par ligne de la feuille, les colonnes séparées par plusieurs espaces : c'est ce
qu'attend facture_lue.py pour y retrouver numéro, date, fournisseur et montants.
"""
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

import facture_lue
import fichiers

# Façons de lire une image, dans l'ordre où elles sont essayées : (découpage de la page, seuillage) — voir reconnaitre.
# Aucune ne suffit toujours : devant un tableau, une photo penchée ou mal éclairée, chacune perd des mots différents.
# L'image est donc relue tant que l'essentiel manque (voir complet), et facture_lue croise les lectures.
LECTURES = ((3, 0), (6, 0), (11, 0))
PAGES_PDF = 8                 # pages dont le texte est lu dans un PDF (les premières et les dernières)
PAGES_IMAGE = 3               # pages d'un PDF scanné dont les caractères sont reconnus (les deux premières et la dernière)
TEXTE_MAXI = 30000            # caractères gardés au plus
POINTS_PAR_POUCE = 300        # finesse des pages changées en images avant la reconnaissance
DELAI_OUTIL = 40              # secondes laissées à un outil pour une page
DELAI_TOTAL = 45              # secondes laissées à la lecture entière d'un fichier (un relais coupe souvent à 60)
CONFIANCE_MINI = 15           # en dessous, un mot reconnu est tenu pour du bruit (tampon, signature, logo)
CONFIANCE_ENDROIT = 50        # confiance moyenne en dessous de laquelle la page a sans doute été lue dans le mauvais sens
COLONNE = '   '               # ce qui sépare deux colonnes dans le texte rendu
# Caractères sans dessin (de commande, de largeur nulle, de sens d'écriture) : retirés du texte gardé — sauf le
# retour à la ligne et la tabulation
RE_INVISIBLES = re.compile('[\x00-\x08\x0b-\x1f\x7f' + ''.join(f'{chr(a)}-{chr(b)}' for a, b in (
    (0x200B, 0x200F), (0x2028, 0x202E), (0x2060, 0x2069), (0xFEFF, 0xFEFF))) + ']')


class LectureImpossible(Exception):
    """Le fichier n'a pas pu être lu ; le message, en français, dit pourquoi et s'affiche tel quel."""


# ─── OUTILS : chacun dans son processus, sans les secrets du serveur ──────────
def outil(nom):
    """Chemin de tesseract ou de pdftoppm, ou None. Les variables TESSERACT_BIN et PDFTOPPM_BIN ont priorité
    (elles désignent un programme, ou un script Python : les essais s'en servent)."""
    force = os.environ.get(f'{nom.upper()}_BIN')
    if force:
        return force if os.path.isfile(force) else shutil.which(force)
    return shutil.which(nom)


def _commande(nom):
    chemin = outil(nom)
    if not chemin:
        return None
    return [sys.executable, chemin] if chemin.endswith('.py') else [chemin]


def _environnement(dossier):
    """Environnement d'un outil : le strict nécessaire. Ni mot de passe de la base, ni clé du serveur."""
    garde = ('PATH', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATHEXT', 'LANG', 'LC_ALL', 'TZ', 'TESSDATA_PREFIX',
             'LD_LIBRARY_PATH', 'PYTHONIOENCODING', 'PYTHONUTF8')
    env = {nom: os.environ[nom] for nom in garde if nom in os.environ}
    env.update(HOME=dossier, TMPDIR=dossier, TEMP=dossier, TMP=dossier, XDG_CACHE_HOME=dossier,
               OMP_THREAD_LIMIT='1')          # Tesseract sur un seul cœur : le serveur reste disponible pour les autres écrans
    return env


def _lancer(commande, dossier, delai=DELAI_OUTIL):
    """Lance un outil et renvoie (code de sortie, sortie, erreurs). Délai dépassé ou outil introuvable : LectureImpossible."""
    try:
        r = subprocess.run(commande, capture_output=True, timeout=max(1, delai), cwd=dossier, env=_environnement(dossier),
                           stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise LectureImpossible('la lecture a pris trop de temps') from None
    except OSError as e:
        raise LectureImpossible(f"un outil de lecture n'a pas pu démarrer ({e.__class__.__name__})") from None
    return r.returncode, r.stdout, r.stderr.decode('utf-8', 'replace')


# ─── PDF : le texte contenu dans le fichier ───────────────────────────────────
def texte_pdf(chemin, dossier, delai=DELAI_OUTIL):
    """(texte, nombre de pages) d'un PDF, lu par pypdf dans un processus à part (ce fichier, lancé comme un programme).
    Texte vide si le PDF n'en contient pas (pages scannées). LectureImpossible si le fichier n'est pas lisible."""
    code, sortie, erreurs = _lancer([sys.executable, os.path.abspath(__file__), '--texte-pdf', chemin], dossier, delai)
    try:
        resultat = json.loads(sortie.decode('utf-8'))
    except ValueError:
        raise LectureImpossible('ce PDF est illisible') from None
    if resultat.get('erreur'):
        raise LectureImpossible(resultat['erreur'])
    return resultat.get('texte', ''), int(resultat.get('pages', 0))


def _pages_a_lire(nombre, maxi):
    """Numéros des pages lues (à partir de 1) : toutes si elles sont peu nombreuses, sinon les premières et les
    dernières — l'en-tête de la facture est au début, ses totaux à la fin."""
    if nombre <= maxi:
        return list(range(1, nombre + 1))
    debut = (maxi + 1) // 2
    return list(range(1, debut + 1)) + list(range(nombre - (maxi - debut) + 1, nombre + 1))


def _lire_texte_pdf(chemin):
    """Dans le processus à part : écrit {'texte', 'pages'} ou {'erreur'} sur la sortie."""
    try:
        import resource                         # Linux : temps de calcul et mémoire bornés
        resource.setrlimit(resource.RLIMIT_CPU, (30, 30))
        resource.setrlimit(resource.RLIMIT_AS, (2 << 30, 2 << 30))
    except Exception:                           # Windows (poste de développement) : seul le délai du lanceur s'applique
        pass
    import logging
    logging.disable(logging.CRITICAL)           # pypdf signale sur la sortie d'erreurs chaque écart d'un PDF à la norme
    try:
        import pypdf
    except ImportError:
        return {'erreur': "le lecteur de PDF (pypdf) n'est pas installé sur le serveur"}
    try:
        lecteur = pypdf.PdfReader(chemin)
        if lecteur.is_encrypted and not lecteur.decrypt(''):
            return {'erreur': 'ce PDF est protégé par un mot de passe'}
        nombre, morceaux, taille = len(lecteur.pages), [], 0
        for numero in _pages_a_lire(nombre, PAGES_PDF):
            page = lecteur.pages[numero - 1]
            try:
                texte = page.extract_text(extraction_mode='layout') or ''
            except Exception:                   # mise en page impossible à suivre : le texte dans l'ordre du fichier
                texte = page.extract_text() or ''
            morceaux.append(texte)
            taille += len(texte)
            if taille > TEXTE_MAXI * 2:
                break
        return {'texte': '\n'.join(morceaux), 'pages': nombre}
    except Exception as e:                      # fichier abîmé, piégé, ou forme que pypdf ne connaît pas
        return {'erreur': f'ce PDF est illisible ({e.__class__.__name__})'}


def texte_suffisant(texte):
    """Vrai si le texte tiré d'un PDF est bien celui d'un document : assez de lettres et de chiffres, et peu de
    signes sans suite (un PDF dont les polices ne disent pas leurs caractères ne rend que du charabia)."""
    utiles = sum(c.isalnum() for c in texte)
    visibles = sum(not c.isspace() for c in texte)
    return utiles >= 40 and utiles >= 0.6 * visibles and '(cid:' not in texte


# ─── PDF : ses pages en images ────────────────────────────────────────────────
def page_en_image(chemin_pdf, numero, dossier, points=POINTS_PAR_POUCE, pour_ecran=False, delai=DELAI_OUTIL):
    """Chemin de l'image d'une page de PDF, fabriquée par pdftoppm : PNG en gris pour la reconnaissance des
    caractères, JPEG en couleurs pour l'affichage."""
    commande = _commande('pdftoppm')
    if not commande:
        raise LectureImpossible("l'outil qui change un PDF en images (pdftoppm) n'est pas installé sur le serveur")
    base = os.path.join(dossier, f'page{numero}')
    options = ['-jpeg', '-jpegopt', 'quality=82'] if pour_ecran else ['-gray', '-png']
    code, _sortie, erreurs = _lancer(commande + ['-r', str(points), '-f', str(numero), '-l', str(numero), '-singlefile',
                                                 *options, chemin_pdf, base], dossier, delai)
    image = base + ('.jpg' if pour_ecran else '.png')
    if code != 0 or not os.path.isfile(image) or os.path.getsize(image) < 100:
        raise LectureImpossible('cette page du PDF ne peut pas être changée en image')
    return image


def image_de_page(donnees_pdf, numero, points=120):
    """Octets JPEG d'une page de PDF, pour la montrer à l'écran à côté du formulaire. LectureImpossible sinon."""
    with tempfile.TemporaryDirectory(prefix='facturna-page-', ignore_cleanup_errors=True) as dossier:
        chemin = os.path.join(dossier, 'scan.pdf')
        with open(chemin, 'wb') as f:
            f.write(donnees_pdf)
        with open(page_en_image(chemin, numero, dossier, points, pour_ecran=True, delai=20), 'rb') as f:
            return f.read()


# ─── IMAGE : reconnaissance des caractères ────────────────────────────────────
def langue():
    """Langue donnée à Tesseract : le français s'il est installé (paquet tesseract-ocr-fra), sinon l'anglais."""
    return 'fra' if 'fra' in etat()['langues'] else 'eng'


def reconnaitre(image, dossier, mode=3, points=0, seuil=0, delai=DELAI_OUTIL):
    """Mots reconnus dans une image, avec leur place : la sortie « tsv » de Tesseract.

    mode : découpage de la page (--psm) — 3 : automatique ; 11 : tout texte, où qu'il soit, sans chercher de colonnes ;
           1 : automatique, page couchée ou tête en bas redressée.
    points : finesse de l'image en points par pouce (--dpi). Sans elle, Tesseract en suppose une très basse, prend les
           traits d'un tableau pour des dessins et laisse de côté les cases qu'ils encadrent — les totaux, souvent.
    seuil : façon de séparer l'encre du papier (thresholding_method) — 0 : un seul seuil pour toute l'image ;
           2 : un seuil par endroit, pour une photo à l'éclairage inégal."""
    commande = _commande('tesseract')
    if not commande:
        raise LectureImpossible("le lecteur de caractères (Tesseract) n'est pas installé sur le serveur")
    options = ['-l', langue(), '--psm', str(mode)] + (['--dpi', str(int(points))] if points else []) \
        + (['-c', f'thresholding_method={int(seuil)}'] if seuil else [])
    code, sortie, erreurs = _lancer(commande + [image, 'stdout', *options, 'tsv'], dossier, delai)
    if code != 0:
        raise LectureImpossible("cette image n'a pas pu être lue" + (' (format non reconnu)' if 'format' in erreurs.lower() or 'read' in erreurs.lower() else ''))
    return sortie.decode('utf-8', 'replace')


def mots_tsv(tsv, echelle=1.0):
    """Mots d'une sortie « tsv » de Tesseract : [{'ligne': (page, bloc, paragraphe, ligne), 'x', 'y', 'l', 'h', 'conf', 'texte'}].
    echelle : ce par quoi multiplier les places, quand l'image lue était une réduction de l'image d'origine."""
    mots = []
    for rangee in tsv.splitlines():
        c = rangee.split('\t')
        if len(c) < 12 or c[0] != '5':
            continue
        try:
            x, y, l, h = (int(v) * echelle for v in c[6:10])
            conf, repere = float(c[10]), (int(c[1]), int(c[2]), int(c[3]), int(c[4]))
        except ValueError:
            continue
        texte = re.sub(r'[\x00-\x1f\x7f]', '', c[11]).strip()
        # Du bruit : mot trop incertain, ou signe isolé venu d'un trait de tableau
        if not texte or conf < CONFIANCE_MINI or l <= 0 or h <= 0 or re.fullmatch(r"[|_~=¦'`.,;*\\\[\]{}()<>«»“”\"-]+", texte) and texte not in ('-', '.'):
            continue
        mots.append({'ligne': repere, 'x': x, 'y': y, 'l': l, 'h': h, 'conf': conf, 'texte': texte})
    return mots


def reunir(lectures):
    """Réunit les mots de plusieurs lectures de la même image (une par découpage de page) : tous ceux de la première,
    puis, des suivantes, ceux qui se trouvent là où rien n'avait encore été lu.

    Pourquoi plusieurs lectures : devant un tableau encadré, Tesseract laisse parfois de côté des cases entières —
    souvent celles des totaux — et ce ne sont pas les mêmes d'un découpage à l'autre."""
    gardes = []
    for rang, mots in enumerate(lectures):
        deja = list(gardes)
        for m in mots:
            couvert = sum(max(0, min(m['x'] + m['l'], g['x'] + g['l']) - max(m['x'], g['x']))
                          * max(0, min(m['y'] + m['h'], g['y'] + g['h']) - max(m['y'], g['y'])) for g in deja)
            if couvert < 0.3 * m['l'] * m['h']:
                gardes.append(dict(m, ligne=(rang,) + tuple(m['ligne'])))
    return gardes


def lignes_tsv(*sorties):
    """Texte d'une page reconnue par Tesseract, remis en lignes : tout ce qui est écrit à la même hauteur de la feuille
    forme une ligne, de gauche à droite, les colonnes séparées par plusieurs espaces. Plusieurs sorties « tsv » de la
    même image (voir reunir) donnent un seul texte ; une sortie peut être donnée avec son échelle : (tsv, 2.0).

    Tesseract découpe la page en blocs (un tableau donne souvent un bloc par colonne) : le libellé « Total TTC » et
    son montant ne se suivent donc pas dans sa sortie. Ici les mots sont rangés d'après leur place sur la feuille.
    Le sens de lecture est mesuré sur les mots eux-mêmes : une photo penchée, une page couchée ou tête en bas
    (redressée par Tesseract, qui rend les places telles qu'elles sont sur l'image) sont remises droites.
    """
    mots = reunir([mots_tsv(*s) if isinstance(s, tuple) else mots_tsv(s) for s in sorties])
    if not mots:
        return []
    par_ligne = {}
    for m in mots:
        m['cx'], m['cy'] = m['x'] + m['l'] / 2, m['y'] + m['h'] / 2
        par_ligne.setdefault(m['ligne'], []).append(m)
    # Sens de lecture : du premier au dernier mot de chaque ligne de Tesseract (les longues lignes pèsent plus)
    sx = sum(l[-1]['cx'] - l[0]['cx'] for l in par_ligne.values())
    sy = sum(l[-1]['cy'] - l[0]['cy'] for l in par_ligne.values())
    angle = math.atan2(sy, sx) if abs(sx) + abs(sy) > 0 else 0.0
    cos, sin = math.cos(angle), math.sin(angle)
    couche = abs(sin) > 0.7                                 # page couchée : largeur et hauteur des mots échangées
    for m in mots:
        m['u'], m['v'] = m['cx'] * cos + m['cy'] * sin, -m['cx'] * sin + m['cy'] * cos       # place sur la feuille redressée
        long, haut = (m['h'], m['l']) if couche else (m['l'], m['h'])
        pente = abs(cos / sin) if couche else abs(sin / cos)
        m['haut'] = max(haut - long * pente, haut * 0.4)    # hauteur du texte, sans l'effet de la pente sur le cadre du mot
        m['long'] = long
    # Écart ordinaire entre deux mots, rapporté à la hauteur du texte : il dépend de la police (large en « machine à écrire »)
    ecarts = []
    for l in par_ligne.values():
        l.sort(key=lambda m: m['u'])
        for a, b in zip(l, l[1:]):
            e = (b['u'] - b['long'] / 2) - (a['u'] + a['long'] / 2)
            if e > 0:
                ecarts.append(e / max(a['haut'], b['haut'], 1))
    seuil = min(max(2.6 * statistics.median(ecarts), 0.9), 3.5) if ecarts else 1.2
    # Lignes de la feuille : les lignes de Tesseract de même hauteur sont réunies
    segments = []
    for l in par_ligne.values():
        segments.append({'mots': l, 'v': statistics.median(m['v'] for m in l), 'h': statistics.median(m['haut'] for m in l)})
    segments.sort(key=lambda s: s['v'])
    rangees = []
    for s in segments:
        for r in reversed(rangees[-6:]):
            if abs(s['v'] - r['v']) <= 0.5 * min(s['h'], r['h']) and not _se_chevauchent(s['mots'], r['mots']):
                r['mots'] += s['mots']
                r['v'] = statistics.median(m['v'] for m in r['mots'])
                r['h'] = statistics.median(m['haut'] for m in r['mots'])
                break
        else:
            rangees.append({'mots': list(s['mots']), 'v': s['v'], 'h': s['h']})
    rangees.sort(key=lambda r: r['v'])
    lignes = []
    for r in rangees:
        r['mots'].sort(key=lambda m: m['u'])
        texte = r['mots'][0]['texte']
        for a, b in zip(r['mots'], r['mots'][1:]):
            e = (b['u'] - b['long'] / 2) - (a['u'] + a['long'] / 2)
            texte += (COLONNE if e > seuil * max(r['h'], 1) else ' ') + b['texte']
        lignes.append(texte)
    return lignes


def _se_chevauchent(mots_a, mots_b):
    """Un mot de l'une des suites est-il écrit au-dessus d'un mot de l'autre ? (deux lignes superposées ne se
    réunissent pas ; un mot qui tombe dans un vide de la ligne, lui, y prend sa place)"""
    for a in mots_a:
        for b in mots_b:
            commun = min(a['u'] + a['long'] / 2, b['u'] + b['long'] / 2) - max(a['u'] - a['long'] / 2, b['u'] - b['long'] / 2)
            if commun > 0.3 * min(a['long'], b['long']):
                return True
    return False


def qualite(tsv):
    """Confiance moyenne de Tesseract dans ce qu'il a reconnu, de 0 à 100 (chaque mot compte pour ses lettres et ses
    chiffres) ; 0 s'il n'a rien reconnu. Une page lue dans le bon sens dépasse 70, même en photo médiocre ; une page
    tête en bas reste sous 40 : c'est ce qui fait retenter la lecture en cherchant le sens de la page."""
    poids = somme = 0
    for rangee in tsv.splitlines():
        c = rangee.split('\t')
        if len(c) >= 12 and c[0] == '5':
            try:
                confiance, signes = float(c[10]), sum(x.isalnum() for x in c[11])
            except ValueError:
                continue
            poids += signes
            somme += max(confiance, 0) * signes
    return somme / poids if poids else 0


def points_estimes(donnees):
    """Finesse probable d'une image (points par pouce), à défaut de la connaître : celle d'une feuille A4 qui remplit
    l'image, comme sur un scan ou une photo cadrée. Entre 100 et 400."""
    taille = fichiers.taille_image(donnees)
    return min(400, max(100, round(max(taille) / 11.7))) if taille and max(taille) > 0 else 200


def complet(textes):
    """Les lectures faites donnent-elles déjà l'essentiel — le numéro, la date, et des montants dont le compte est
    bon ? Alors il est inutile de relire l'image autrement."""
    p = facture_lue.analyser(facture_lue.SEPARATEUR.join(textes))
    return bool(p['numero'] and p['date'] and p['compte_bon'])


def textes_images(images, dossier, fin, points):
    """Texte des images d'un document (une par page), lues de plusieurs façons tant que l'essentiel manque : une
    liste de textes, un par façon de lire (voir LECTURES), chacun couvrant toutes les pages.

    Première lecture presque vide (page couchée ou tête en bas) : elle est refaite en laissant Tesseract chercher le
    sens de la page, et la meilleure des deux est gardée."""
    textes = []
    for rang, (mode, seuil) in enumerate(LECTURES):
        if textes and (fin - time.time() < 6 * len(images) or complet(textes)):
            break
        lignes = []
        for image in images:
            if fin - time.time() < 3:
                break
            try:
                tsv = reconnaitre(image, dossier, mode, points, seuil, delai=min(DELAI_OUTIL, fin - time.time()))
                if rang == 0 and qualite(tsv) < CONFIANCE_ENDROIT and fin - time.time() > 8:
                    autre = reconnaitre(image, dossier, 1, points, seuil, delai=min(DELAI_OUTIL, fin - time.time()))
                    tsv = autre if qualite(autre) > qualite(tsv) else tsv
            except LectureImpossible:
                if rang == 0 and not lignes:
                    raise                       # rien n'a pu être lu : la raison est dite à l'utilisateur
                continue
            lignes += lignes_tsv(tsv)
        texte = _propre('\n'.join(lignes))
        if texte:
            textes.append(texte)
    return textes


# ─── LECTURE D'UN FICHIER ─────────────────────────────────────────────────────
def _propre(texte):
    """Texte gardé : sans caractère de commande, lignes vides en trop retirées, longueur bornée."""
    texte = RE_INVISIBLES.sub('', texte.replace('\r', ''))
    lignes = [l.rstrip() for l in texte.split('\n')]
    sortie = []
    for l in lignes:
        if l or (sortie and sortie[-1]):
            sortie.append(l[:400])
    return '\n'.join(sortie).strip('\n')[:TEXTE_MAXI]


def lire(donnees, mime):
    """Lit un fichier reçu (PDF ou image, déjà contrôlé par fichiers.type_fichier) : {'texte', 'moyen', 'pages', 'erreur'}.

    moyen : 'pdf' (texte contenu dans le PDF), 'image' (caractères reconnus), '' si rien n'a pu être lu ;
    erreur : la raison, en français, quand le texte est vide ou incomplet. Ne lève jamais d'erreur."""
    fin = time.time() + DELAI_TOTAL
    resultat = {'texte': '', 'moyen': '', 'pages': 1, 'erreur': ''}
    try:
        with tempfile.TemporaryDirectory(prefix='facturna-lecture-', ignore_cleanup_errors=True) as dossier:
            if mime == 'application/pdf':
                chemin = os.path.join(dossier, 'scan.pdf')
                with open(chemin, 'wb') as f:
                    f.write(donnees)
                try:
                    texte, pages = texte_pdf(chemin, dossier)
                except LectureImpossible as e:
                    texte, pages, resultat['erreur'] = '', 0, str(e)
                resultat['pages'] = max(pages, 1)
                if texte_suffisant(texte):
                    return dict(resultat, texte=_propre(texte), moyen='pdf', erreur='')
                # PDF sans texte : des pages scannées. Les deux premières et la dernière sont changées en images, puis lues
                # (une page qui ne se laisse pas changer en image n'empêche pas de lire les autres)
                images, panne = [], None
                for numero in _pages_a_lire(max(pages, 1), PAGES_IMAGE):
                    try:
                        images.append(page_en_image(chemin, numero, dossier, delai=min(DELAI_OUTIL, fin - time.time())))
                    except LectureImpossible as e:
                        panne = e
                if not images:
                    raise panne
                points = POINTS_PAR_POUCE
            else:
                images = [os.path.join(dossier, 'scan' + {'image/png': '.png', 'image/jpeg': '.jpg', 'image/gif': '.gif',
                                                          'image/webp': '.webp'}.get(mime, ''))]
                with open(images[0], 'wb') as f:
                    f.write(donnees)
                points = points_estimes(donnees)
            textes = textes_images(images, dossier, fin, points)
            if textes:
                return dict(resultat, texte=facture_lue.SEPARATEUR.join(textes), moyen='image', erreur='')
            return dict(resultat, erreur="aucun texte n'a été reconnu sur ce document")
    except LectureImpossible as e:
        return dict(resultat, erreur=resultat['erreur'] or str(e))      # la première raison est la plus parlante
    except Exception as e:                      # ne doit jamais empêcher la saisie à la main
        return dict(resultat, erreur=f'la lecture a échoué ({e.__class__.__name__})')


def lire_scanne(donnees_pdf, points=200):
    """Texte de la première page d'un PDF, lue comme une image — sans se servir du texte du fichier : c'est l'essai
    de la chaîne des scans (vues_scans.essai_lecture). LectureImpossible si un outil manque ou échoue."""
    with tempfile.TemporaryDirectory(prefix='facturna-essai-', ignore_cleanup_errors=True) as dossier:
        chemin = os.path.join(dossier, 'essai.pdf')
        with open(chemin, 'wb') as f:
            f.write(donnees_pdf)
        image = page_en_image(chemin, 1, dossier, points)
        return '\n'.join(lignes_tsv(reconnaitre(image, dossier, 3, points)))


# ─── ÉTAT DES OUTILS ──────────────────────────────────────────────────────────
_ETAT = {}


def etat(relire=False):
    """Ce qui est installé pour lire les scans : {'tesseract': version ou '', 'langues': [...], 'pdftoppm': version ou '',
    'pypdf': version ou ''}. Constaté une fois par processus."""
    if _ETAT and not relire:
        return _ETAT
    constat = {'tesseract': '', 'langues': [], 'pdftoppm': '', 'pypdf': ''}
    with tempfile.TemporaryDirectory(prefix='facturna-etat-', ignore_cleanup_errors=True) as dossier:
        commande = _commande('tesseract')
        if commande:
            try:
                code, sortie, erreurs = _lancer(commande + ['--version'], dossier, 15)
                m = re.search(r'tesseract\s+v?([\w.\-]+)', (sortie.decode('utf-8', 'replace') + erreurs))
                constat['tesseract'] = (m.group(1) if m else 'présent')[:30] if code == 0 else ''
                code, sortie, erreurs = _lancer(commande + ['--list-langs'], dossier, 15)
                constat['langues'] = [l.strip() for l in (sortie.decode('utf-8', 'replace') + erreurs).splitlines()
                                      if re.fullmatch(r'[a-z_]{3,12}', l.strip())] if code == 0 else []
            except LectureImpossible:
                pass
        commande = _commande('pdftoppm')
        if commande:
            try:
                code, sortie, erreurs = _lancer(commande + ['-v'], dossier, 15)
                m = re.search(r'pdftoppm\s+version\s+([\w.\-]+)', sortie.decode('utf-8', 'replace') + erreurs)
                constat['pdftoppm'] = (m.group(1) if m else 'présent')[:30]
            except LectureImpossible:
                pass
    try:
        import pypdf
        constat['pypdf'] = pypdf.__version__
    except ImportError:
        pass
    _ETAT.clear()
    _ETAT.update(constat)
    return _ETAT


def resume_etat():
    """Ce que le logiciel sait lire, en une phrase pour l'écran et pour /healthz/lecture."""
    e = etat()
    manques = []
    if not e['pypdf']:
        manques.append('lecteur de PDF absent')
    if not e['tesseract']:
        manques.append('lecteur de caractères absent')
    elif 'fra' not in e['langues']:
        manques.append('français absent du lecteur de caractères')
    if not e['pdftoppm']:
        manques.append('outil des PDF scannés absent')
    return ', '.join(manques)


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--texte-pdf':
        sys.stdout.write(json.dumps(_lire_texte_pdf(sys.argv[2])))
