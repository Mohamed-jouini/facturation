"""Essais rapides des modules utilitaires : pdf.py, tableur.py, fichiers.py, courriel.py."""
import io, sys, time
from datetime import date

import os
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pdf, tableur, fichiers, courriel
from pypdf import PdfReader
from openpyxl import load_workbook

fails = []
def check(nom, cond, info=''):
    print(('OK   ' if cond else 'FAIL ') + nom + (f'   [{info}]' if not cond else ''))
    if not cond: fails.append(nom)

# ── PDF ──
print('navigateur :', pdf.navigateur())
html = """<!DOCTYPE html><html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="script-src 'none'; object-src 'none'"><style>
@page { size: A4; margin: 0 } body { margin: 0 }
.p { width: 210mm; min-height: 296mm; background: #F8F2E9; padding: 20mm; font-family: Arial }
h1 { color: #B8914F }
</style></head><body><div class="p"><h1>Facture d'essai — éàç</h1><p>مرحبا بالعالم</p>
<script>document.body.innerHTML = 'SCRIPT EXECUTE'</script></div></body></html>"""
t = time.time()
data = pdf.html_vers_pdf(html)
print(f'pdf : {len(data)} octets en {time.time() - t:.1f} s')
r = PdfReader(io.BytesIO(data))
box = r.pages[0].mediabox
texte = r.pages[0].extract_text()
check('PDF : en-tête %PDF', data[:5] == b'%PDF-')
check('PDF : une seule page', len(r.pages) == 1, len(r.pages))
check('PDF : format A4 exact (210 × 297 mm, soit 595,276 × 841,89 points)',
      abs(float(box.width) - 595.276) < 0.01 and abs(float(box.height) - 841.89) < 0.01, (box.width, box.height))
# Le navigateur écrit 594,96 × 841,92 points ; pdf.py réécrit cette taille sur place, sans décaler la suite du fichier
adresses = int(data[data.rindex(b'startxref') + 9:data.rindex(b'%%EOF')].strip())
check('PDF : taille réécrite sur place — la table des adresses du fichier est toujours où le fichier le dit',
      data[adresses:adresses + 4] == b'xref' and b'/MediaBox [0 0 595.276 841.89 ' in data, data[adresses:adresses + 20])
brut = b'%PDF-1.4\n3 0 obj\n<</Type /Page\n/MediaBox [0 0 594.95996 841.91998]\n/Parent 2 0 R>>\nendobj\n'
exact = pdf.format_exact(brut)
check('PDF : la feuille arrondie par le navigateur retrouve 210 × 297 mm, sans changer la longueur du fichier ; refaite, la correction ne change plus rien',
      b'/MediaBox [0 0 595.276 841.89     ]' in exact and len(exact) == len(brut) and pdf.format_exact(exact) == exact, exact)
courtes = pdf.format_exact(b'<</MediaBox [0 0 595.92 841.92]>> <</MediaBox [0 0 596 842]>> <</MediaBox [0 0 595 842]>>')
check('PDF : une taille écrite plus court est remplacée par la plus précise qui tient à sa place',
      courtes == b'<</MediaBox [0 0 595.28 841.89]>> <</MediaBox [0 0 595 842]>> <</MediaBox [0 0 595 842]>>', courtes)
autres = b'<</MediaBox [0 0 612 792]>> <</MediaBox [0 0 419.52 595.2]>> <</MediaBox [0 0 841.89 595.276]>>'
check("PDF : une page d'un autre format (Letter, A5, A4 couché) n'est pas touchée", pdf.format_exact(autres) == autres)
check('PDF : texte accentué présent', 'Facture d' in texte and 'éàç' in texte, texte[:80])
check('PDF : aucun script exécuté', 'SCRIPT EXECUTE' not in texte)
check('PDF : ni en-tête ni pied du navigateur', 'file://' not in texte and 'document.html' not in texte, texte[-120:])

# ── Tableur ──
f = {'titre': 'Journal [ventes]: 2026/12', 'entetes': ['Date', 'N°', 'Client', 'HT', 'Nb'],
     'lignes': [[date(2026, 3, 15), 'FA-2026-0001', 'Société Alpha', 1234.5, 2],
                [date(2026, 3, 16), '=1+1', '+33 CLIENT', -400.0, 1],
                [None, '@SUM(A1)', '-rien', 0.0, 0]],
     'total': ['Total', None, None, 834.5, 3]}
x = tableur.classeur_xlsx([f, dict(f, titre='Deuxième')])
wb = load_workbook(io.BytesIO(x))
ws = wb.worksheets[0]
check('xlsx : 2 feuilles, titre nettoyé', len(wb.worksheets) == 2 and ws.title == 'Journal  ventes   2026 12', ws.title)
check('xlsx : date typée', ws['A2'].value.date() == date(2026, 3, 15) and ws['A2'].number_format == 'DD/MM/YYYY', ws['A2'].value)
check('xlsx : montant numérique', ws['D2'].value == 1234.5 and ws['D2'].data_type == 'n' and ws['D2'].number_format == '#,##0.000')
check('xlsx : formule neutralisée (texte)', ws['B3'].value == '=1+1' and ws['B3'].data_type == 's' and ws['C3'].data_type == 's', (ws['B3'].value, ws['B3'].data_type))
check('xlsx : ligne de total en gras', ws['A5'].value == 'Total' and ws['A5'].font.bold and ws['D5'].value == 834.5)
check('xlsx : en-tête figé', ws.freeze_panes == 'A2')
c = tableur.fichier_csv(f).decode('utf-8')
check('csv : marque UTF-8 + séparateur ;', c.startswith('\ufeffDate;N°;Client;HT;Nb\r\n'), c[:40])
check('csv : date et virgule décimale', '15/03/2026;FA-2026-0001;Société Alpha;1234,500;2' in c, c)
check("csv : formules précédées d'une apostrophe", "'=1+1;'+33 CLIENT;-400,000" in c and "'@SUM(A1);'-rien" in c, c)

# ── Fichiers ──
check('type : PDF', fichiers.type_fichier(b'%PDF-1.7 ...') == ('pdf', 'application/pdf'))
check('type : PNG / JPG / WEBP', fichiers.type_fichier(b'\x89PNG\r\n\x1a\n000')[0] == 'png' and fichiers.type_fichier(b'\xff\xd8\xff\xe0')[0] == 'jpg'
      and fichiers.type_fichier(b'RIFF0000WEBPVP8 ')[0] == 'webp')
check('type : exécutable / HTML / SVG refusés', all(fichiers.type_fichier(b) is None for b in (b'MZ\x90\x00', b'<html>', b'<svg xmlns', b'', b'PK\x03\x04')))
check('type_image : le PDF n\'est pas une image', fichiers.type_image(b'%PDF-1.4') is None and fichiers.type_image(b'GIF89a') == 'gif')
check('nom : chemin et extension corrigés', fichiers.nom_propre('C:\\Users\\x\\..\\facture mars.PDF', 'pdf') == 'facture mars.pdf', fichiers.nom_propre('C:\\Users\\x\\..\\facture mars.PDF', 'pdf'))
check('nom : traversée de dossier neutralisée', fichiers.nom_propre('../../etc/passwd', 'pdf') == 'passwd.pdf' and fichiers.nom_propre('', 'png') == 'piece.png')
check('nom : arabe conservé', fichiers.nom_propre('فاتورة.jpeg', 'jpg') == 'فاتورة.jpg')

# ── Courriel (sans réseau) ──
check('adresses : liste', courriel.adresses('a@x.tn; b@y.co.tn , a@x.tn') == ['a@x.tn', 'b@y.co.tn'])
for mauvaise in ('pas-une-adresse', 'a@b', 'x@y.tn\nBcc: pirate@z.tn', 'a b@x.tn<script>'):
    try:
        courriel.adresses(mauvaise); ok = False
    except ValueError:
        ok = True
    if mauvaise == 'a b@x.tn<script>':      # « a » puis « b@x.tn<script> » : la 1re partie est déjà invalide
        pass
    check(f'adresses : refus de {mauvaise!r:.30}', ok)
check('modèle : variables', courriel.remplir('{type} n° {numero} — {inconnue} {societe.__class__}', {'type': 'Facture', 'numero': 'FA-1', 'societe': 'S'})
      == 'Facture n° FA-1 — {inconnue} {societe.__class__}')
try:
    courriel.envoyer({'host': '', 'expediteur': ''}, ['a@x.tn'], 'o', 't'); ok = False
except courriel.CourrielErreur as e:
    ok = 'configuré' in str(e)
check('envoi : refus net si non configuré', ok)
try:
    courriel.envoyer({'host': '127.0.0.1', 'port': 1, 'securite': 'aucune', 'expediteur': 'a@x.tn'}, ['b@y.tn'], 'o', 't'); ok = False
except courriel.CourrielErreur as e:
    ok = 'Connexion impossible' in str(e)
check('envoi : serveur injoignable → message clair', ok)

# ── Courriel : identification auprès du serveur d'envoi (faux serveur local qui exige un mot de passe) ──
from outils import serveur_auth


def essai(port, compte, mdp):
    """Envoie un message ; renvoie None si tout va bien, sinon le message d'erreur destiné à l'utilisateur."""
    cfg = {'host': '127.0.0.1', 'port': port, 'securite': 'aucune', 'user': compte, 'password': mdp, 'expediteur': 'f@exemple.tn'}
    try:
        courriel.envoyer(cfg, ['client@exemple.tn'], 'Essai', 'Bonjour')
    except courriel.CourrielErreur as e:
        return str(e)
    except Exception as e:                       # toute autre erreur serait une page d'erreur pour l'utilisateur
        return f'ERREUR INTERNE {type(e).__name__}: {e}'


ctl, boite, port = serveur_auth('boite@exemple.tn', 'Code-Boite-2026')
try:
    check('identification : bon mot de passe → message envoyé', essai(port, 'boite@exemple.tn', 'Code-Boite-2026') is None and len(boite.recus) == 1,
          (essai, boite.presentes))
    r = essai(port, 'boite@exemple.tn', 'Mauvais-Code')
    check("identification refusée : la réponse exacte du serveur est citée, avec le conseil utile",
          r is not None and r.startswith("Identifiant ou mot de passe refusé par le serveur d'envoi (« 535 ") and 'pas celui de Facturna' in r
          and 'partie avant @' in r and len(r) <= 300, r)
    r = essai(port, 'boite@exemple.tn', 'Code-Boite-2026 ')
    check('identification refusée : une espace en trop autour du mot de passe est signalée', r is not None and 'espace' in r, r)
    r = essai(port, 'boite@exemple.tn', '')
    check('identification refusée : un mot de passe absent est signalé', r is not None and "aucun mot de passe n'est enregistré" in r, r)
finally:
    ctl.stop()

# Mot de passe accentué : autrefois une erreur interne (Python n'accepte que l'ASCII), désormais transmis en UTF-8
for methodes, nom in (([], 'PLAIN'), (['PLAIN'], 'LOGIN')):
    ctl, boite, port = serveur_auth('compté@exemple.tn', 'Mot-de-passé-€-ç', auth_exclude_mechanism=methodes)
    try:
        r = essai(port, 'compté@exemple.tn', 'Mot-de-passé-€-ç')
        check(f'identification : mot de passe accentué accepté, envoyé en UTF-8 (méthode {nom})',
              r is None and len(boite.recus) == 1 and boite.presentes[-1] == (nom, 'compté@exemple.tn'.encode(), 'Mot-de-passé-€-ç'.encode()),
              (r, boite.presentes))
        r = essai(port, 'compté@exemple.tn', 'Mot-de-passé-€-x')
        check(f'identification : mot de passe accentué erroné → refus expliqué, sans erreur interne (méthode {nom})',
              r is not None and r.startswith("Identifiant ou mot de passe refusé"), r)
    finally:
        ctl.stop()

# ── Icônes de l'interface ──
import re
import xml.dom.minidom
import icones
RACINE = sys.path[0]
dessin = str(icones.icone('facture'))
check('icône : balise SVG au trait, couleur du texte, ignorée par les lecteurs d\'écran',
      dessin.startswith('<svg class="ic"') and 'stroke="currentColor"' in dessin and 'fill="none"' in dessin and 'aria-hidden="true"' in dessin)
check('icône : nom inconnu → rien, sans erreur', str(icones.icone('inexistante')) == '' and str(icones.icone('facture', 'grande')).startswith('<svg class="ic grande"'))
mal_formees = []
for nom in icones.ICONES:
    try:
        xml.dom.minidom.parseString(str(icones.icone(nom)))
    except Exception:
        mal_formees.append(nom)
check(f'icônes : les {len(icones.ICONES)} dessins sont des SVG bien formés, sans script ni lien externe',
      mal_formees == [] and not any(re.search(r'script|href|url\(|on[a-z]+=', d) for d in icones.ICONES.values()), mal_formees)
utilisees, inconnues = set(), set()
EMOJI = re.compile('[\U0001F300-\U0001FAFF☀-➿⏩-⏿⬀-⯿＋▶]')
avec_emoji = []
for fichier in sorted(os.listdir(os.path.join(RACINE, 'templates'))):
    page = io.open(os.path.join(RACINE, 'templates', fichier), encoding='utf-8').read()
    for nom in re.findall(r"ico\('([a-z_]+)'", page):
        utilisees.add(nom)
        if nom not in icones.ICONES:
            inconnues.add((fichier, nom))
    if EMOJI.search(page):
        avec_emoji.append(fichier)
check('icônes : chaque nom utilisé dans une page existe', inconnues == set() and len(utilisees) >= 30, sorted(inconnues))
check('icônes : plus aucun emoji dans les pages', avec_emoji == [], avec_emoji)

# ── Logo du logiciel (dossier static/) ──
import struct
def image_png(nom):
    """(largeur, hauteur, type de couleurs) d'un PNG du dossier static/ : type 6 = avec transparence, 2 = image pleine."""
    with open(os.path.join(RACINE, 'static', nom), 'rb') as f:
        debut = f.read(26)
    if debut[:8] != b'\x89PNG\r\n\x1a\n':
        raise ValueError('pas un PNG')
    return struct.unpack('>II', debut[16:24]) + (debut[25],)

# nom : (largeur ou None, hauteur, type de couleurs)
attendu = {'logo-clair.png': (None, 256, 6), 'logo-fonce.png': (None, 256, 6), 'favicon.png': (64, 64, 6),
           'icone-192.png': (192, 192, 6), 'icone-512.png': (512, 512, 6),
           # icônes d'écran d'accueil : pleines, sans transparence (l'iPhone noircit les coins transparents)
           'icone-apple.png': (180, 180, 2), 'icone-pleine-512.png': (512, 512, 2)}
mauvais = []
for nom, (largeur, hauteur, couleurs) in attendu.items():
    try:
        w, h, c = image_png(nom)
        if h != hauteur or (largeur and w != largeur) or c != couleurs:
            mauvais.append((nom, w, h, c))
    except (OSError, ValueError) as e:
        mauvais.append((nom, str(e)))
check('logo : les fichiers sont des PNG à la bonne taille, transparents ou pleins selon leur usage', mauvais == [], mauvais)
docker = io.open(os.path.join(RACINE, 'Dockerfile'), encoding='utf-8').read()
check("logo : le dossier static est copié dans l'image Docker", 'static ./static' in docker)

# ── Déploiement : version en service, mise à jour, pages gardées en mémoire par le navigateur ──
import shutil
import subprocess
import yaml
compose = yaml.safe_load(io.open(os.path.join(RACINE, 'docker-compose.yml'), encoding='utf-8'))
constructions = [compose['services'][s].get('build') for s in ('app', 'relances')]
check('version : transmise à la construction des deux conteneurs, et retenue dans l\'image',
      constructions == [{'context': '.', 'args': {'VERSION': '${VERSION:-dev}'}}] * 2
      and 'ARG VERSION=dev' in docker and 'ENV FACTURNA_VERSION=${VERSION}' in docker, constructions)
check('proxy : adresse servie et certificat interne réglables par .env',
      compose['services']['caddy']['environment'].get('SITE') == '${SITE:-${DOMAIN}}'
      and compose['services']['caddy']['environment'].get('TLS') == '${TLS:-}')
bash = shutil.which('bash')
if bash:
    faux = [s for s in ('install.sh', 'mettre-a-jour.sh', 'backup.sh', 'restore.sh', 'securiser-serveur.sh')
            if subprocess.run([bash, '-n', s], cwd=RACINE, capture_output=True).returncode != 0]
    check('scripts du serveur : syntaxe correcte, fins de ligne Unix',
          faux == [] and not any(b'\r' in open(os.path.join(RACINE, s), 'rb').read()
                                 for s in ('install.sh', 'mettre-a-jour.sh', 'backup.sh', 'restore.sh', 'securiser-serveur.sh', 'Caddyfile', 'Dockerfile')), faux)
gardees = [f for f in ('base.html', 'login.html')
           if "addEventListener('pageshow'" not in io.open(os.path.join(RACINE, 'templates', f), encoding='utf-8').read()]
check('flèches du navigateur : une page ressortie de sa mémoire est redemandée au serveur', gardees == [], gardees)

# ── Téléphone : écran d'accueil, menu coulissant, tableaux en fiches ──
import json
lire = lambda *chemin: io.open(os.path.join(RACINE, *chemin), encoding='utf-8').read()
manifeste = json.loads(lire('static', 'manifest.json'))
check("téléphone : fiche d'application valide (nom, plein écran, couleurs du logiciel, adresses relatives)",
      manifeste.get('name') == 'Facturna' and manifeste.get('display') == 'standalone' and manifeste.get('lang') == 'fr'
      and manifeste.get('theme_color') == '#3A4030' and manifeste.get('background_color') == '#F2EDE3'
      # relatives au dossier static/ : l'application reste installable derrière un préfixe d'adresse
      and manifeste.get('start_url') == '../' and manifeste.get('scope') == '../', manifeste)
icones_ecran, fausses = manifeste.get('icons', []), []
for i in icones_ecran:
    try:
        w, h, c = image_png(i['src'])
        if i.get('sizes') != f'{w}x{h}' or i.get('type') != 'image/png' or (i.get('purpose') == 'maskable' and c != 2):
            fausses.append(i)
    except (OSError, ValueError, KeyError) as e:
        fausses.append((i, str(e)))
check("téléphone : chaque icône annoncée existe à la taille dite ; l'icône découpable est pleine",
      fausses == [] and {i.get('sizes') for i in icones_ecran} >= {'192x192', '512x512'}
      and any(i.get('purpose') == 'maskable' for i in icones_ecran), fausses)
base, connexion_html = lire('templates', 'base.html'), lire('templates', 'login.html')
sans = [n for n, page in (('base.html', base), ('login.html', connexion_html))
        if not all(m in page for m in ('name="viewport" content="width=device-width, initial-scale=1.0"',
                                       'rel="manifest" href="{{ BASE }}/static/manifest.json"',
                                       'name="theme-color" content="#3A4030"',
                                       'rel="apple-touch-icon" href="{{ BASE }}/static/icone-apple.png"'))]
check("téléphone : les deux gabarits annoncent l'écran, la fiche d'application et l'icône", sans == [], sans)
check('téléphone : icône du bouton de menu', 'menu' in icones.ICONES and 'fermer' in icones.ICONES)
styles = base[base.index('<style>'):base.index('</style>')]
tablette = styles[styles.index('@media screen and (max-width: 860px)'):styles.index('@media screen and (max-width: 700px)')]
telephone = styles[styles.index('@media screen and (max-width: 700px)'):styles.index('@media print')]
check('téléphone : sous 860 px, barre en haut et menu dans un volet coulissant',
      '.barre { display: flex' in tablette and 'transform: translateX(-104%)' in tablette and '.menu-ouvert .side { transform: none; visibility: visible;' in tablette
      and '.barre, .voile, .fermer-menu { display: none; }' in styles[:styles.index('@media screen and (max-width: 860px)')])
# Une feuille A4 fait 794 px de large : sans « screen », les règles du téléphone s'appliqueraient au papier
sur_papier = [(f, r) for f in sorted(os.listdir(os.path.join(RACINE, 'templates'))) if f not in ('document_pdf.html', 'certificat.html')
              for r in re.findall(r'@media[^{]*max-width: ?(?:860|720|700|520)px[^{]*', lire('templates', f)) if 'screen' not in r and 'print' not in r]
check("téléphone : ses règles ne s'appliquent qu'à l'écran, jamais à l'impression", sur_papier == [], sur_papier)
check("téléphone : menu fermé hors d'atteinte du clavier ; barre du haut et menu jamais imprimés",
      'visibility: hidden; transition: transform .22s ease, visibility 0s linear .22s;' in tablette
      and '.side, .barre, .voile, .flash-zone, .no-print { display: none !important; }' in styles[styles.index('@media print'):])
check('téléphone : champs en 16 px (pas de zoom automatique sur iPhone), formulaires sur une colonne',
      'input, select, textarea { font-size: 16px;' in telephone and '.form-grid, .form-grid.trois { grid-template-columns: minmax(0, 1fr); }' in tablette
      and '.champ input { font-size: 16px;' in connexion_html)
check('téléphone : tableaux larges en fiches, libellé de colonne au-dessus de chaque valeur',
      'table.t-cartes thead { display: none; }' in telephone and 'content: attr(data-label)' in telephone
      and "table.classList.add('t-cartes')" in base and "setAttribute('data-label'" in base and 'MutationObserver' in base)
check("téléphone : fenêtres d'action en bas de l'écran, refermées par un appui en dehors",
      'details.pop > .boite, details.pw[open] > form {' in tablette and "details.pop[open], details.pw[open]" in base)
# Largeur utile dans une carte sur un téléphone de 320 px : 266 px. Au-delà, un bloc de largeur fixe sortirait de l'écran.
ecrans = [f for f in sorted(os.listdir(os.path.join(RACINE, 'templates'))) if f not in ('document_pdf.html', 'certificat.html')]
trop_larges, colonnes_fixes = [], []
for f in ecrans:
    for style in re.findall(r'style="([^"]*)"', lire('templates', f)):
        if any(int(v) > 260 for v in re.findall(r'(?<![-\w])(?:min-)?width\s*:\s*(\d+)px', style)):
            trop_larges.append((f, style))
        if 'grid-template-columns' in style:
            colonnes_fixes.append((f, style))
check('téléphone : aucun bloc de largeur fixe supérieure à 260 px dans les écrans', trop_larges == [], trop_larges)
check('téléphone : aucune grille figée dans une balise (elle resterait sur plusieurs colonnes)', colonnes_fixes == [], colonnes_fixes)
imprimables = [lire('templates', f) for f in ('document_pdf.html', 'certificat.html')]
check('téléphone : la feuille imprimable est montrée en entier (840 px de large), avec un grand bouton « Imprimer » jamais imprimé',
      all('<meta name="viewport" content="width=840">' in p and '@media screen and (max-device-width: 600px)' in p
          and 'class="btn-print no-print"' in p and '.no-print { display: none !important; }' in p for p in imprimables))
exercices_html = lire('templates', 'exercices.html')
check("téléphone : une fenêtre plus haute que l'écran défile au lieu d'être coupée",
      'overflow-y:auto' in exercices_html[exercices_html.index('.modal-overlay {'):exercices_html.index('.modal-overlay.open')]
      and 'margin:auto' in exercices_html[exercices_html.index('.modal {'):exercices_html.index('.modal h3')])
check('téléphone : listes de comptes en fiches, colonnes secondaires des documents masquées',
      all('<table data-cartes="oui">' in lire('templates', f) for f in ('utilisateurs.html', 'plateforme_operateurs.html'))
      and lire('templates', 'documents.html').count('data-mobile="non"') == 2)

# ── Logo d'une société : lecture d'un PNG, recadrage, passage en clair (logo.py, sans bibliothèque d'images) ──
# Les fichiers d'essai sont fabriqués à la main, dans toutes les variantes du format ; test_ecran.py fait vérifier
# par un vrai navigateur que cette fabrication suit bien la norme.
import logo
from outils import motif, png_essai


def essai_lecture(nom, genre, bits, lignes, attendu, **options):
    """Le fichier est lu avec chaque filtre de ligne, seul puis en alternance : les points doivent être ceux attendus."""
    largeur, hauteur = options.pop('largeur'), len(lignes)
    rates = []
    for filtres in ((0,), (1,), (2,), (3,), (4,), (0, 1, 2, 3, 4), (4, 3, 2, 1, 0)):
        try:
            lu = logo.lire_png(png_essai(largeur, hauteur, genre, bits, lignes, filtres, **options))
            if lu != (largeur, hauteur, bytearray(attendu)):
                rates.append(filtres)
        except Exception as e:
            rates.append((filtres, repr(e)))
    check(f'logo : lecture d\'un PNG {nom}, quel que soit le filtre de ses lignes', rates == [], rates)


L, H = 9, 7
couleurs = motif(L * H * 4)                                             # rouge, vert, bleu, opacité
essai_lecture('en couleurs avec opacité', 6, 8, [couleurs[y * L * 4:(y + 1) * L * 4] for y in range(H)], couleurs, largeur=L)
rvb = motif(L * H * 3, 1)
essai_lecture('en couleurs sans opacité', 2, 8, [rvb[y * L * 3:(y + 1) * L * 3] for y in range(H)],
              b''.join(rvb[i:i + 3] + b'\xff' for i in range(0, len(rvb), 3)), largeur=L)
cle = rvb[12:15]                                                        # couleur du 5e point, déclarée transparente
essai_lecture('en couleurs avec une couleur transparente', 2, 8, [rvb[y * L * 3:(y + 1) * L * 3] for y in range(H)],
              b''.join(rvb[i:i + 3] + (b'\x00' if rvb[i:i + 3] == cle else b'\xff') for i in range(0, len(rvb), 3)),
              largeur=L, trns=b''.join(bytes([0, v]) for v in cle))
ga = motif(L * H * 2, 2)
essai_lecture('en gris avec opacité', 4, 8, [ga[y * L * 2:(y + 1) * L * 2] for y in range(H)],
              b''.join(bytes([ga[i]] * 3 + [ga[i + 1]]) for i in range(0, len(ga), 2)), largeur=L)
gris = motif(L * H, 3)
essai_lecture('en gris avec un gris transparent', 0, 8, [gris[y * L:(y + 1) * L] for y in range(H)],
              b''.join(bytes([v] * 3 + [0 if v == gris[4] else 255]) for v in gris), largeur=L, trns=bytes([0, gris[4]]))
seize = motif(L * H * 8, 4)                                             # 16 bits par valeur : l'octet de poids fort est gardé
essai_lecture('en couleurs sur 16 bits', 6, 16, [seize[y * L * 8:(y + 1) * L * 8] for y in range(H)], seize[0::2], largeur=L)
palette = motif(4 * 3, 5)                                               # quatre couleurs, la 3e à demi transparente, la 4e invisible
numeros = [(x + 2 * y) % 4 for y in range(H) for x in range(L)]
opacite_palette = [255, 255, 128, 0]
attendu_palette = b''.join(palette[3 * i:3 * i + 3] + bytes([opacite_palette[i]]) for i in numeros)
essai_lecture('à palette (8 bits)', 3, 8, [bytes(numeros[y * L:(y + 1) * L]) for y in range(H)], attendu_palette,
              largeur=L, palette=palette, trns=bytes(opacite_palette))


def tasser(valeurs, bits):
    """Range des valeurs de 1, 2 ou 4 bits dans des octets, les premières en tête (une ligne de PNG)."""
    sortie = bytearray((len(valeurs) * bits + 7) // 8)
    for i, v in enumerate(valeurs):
        sortie[i * bits // 8] |= v << (8 - bits - (i * bits) % 8)
    return bytes(sortie)


essai_lecture('à palette (2 bits)', 3, 2, [tasser(numeros[y * L:(y + 1) * L], 2) for y in range(H)], attendu_palette,
              largeur=L, palette=palette, trns=bytes(opacite_palette))
for bits in (1, 2, 4):
    maxi = (1 << bits) - 1
    niveaux = [(x * 3 + y) % (maxi + 1) for y in range(H) for x in range(L)]
    essai_lecture(f'en gris sur {bits} bit(s)', 0, bits, [tasser(niveaux[y * L:(y + 1) * L], bits) for y in range(H)],
                  b''.join(bytes([v * 255 // maxi] * 3 + [255]) for v in niveaux), largeur=L)

relu = logo.lire_png(logo.ecrire_png(L, H, couleurs))
check('logo : un PNG écrit par le module se relit à l\'identique', relu == (L, H, bytearray(couleurs)))
vrai = open(os.path.join(RACINE, 'static', 'logo-fonce.png'), 'rb').read()      # écrit par un autre logiciel
lu = logo.lire_png(vrai)
check('logo : le logo du logiciel (fichier réel) est lu à sa taille', lu[:2] == image_png('logo-fonce.png')[:2] and len(lu[2]) == lu[0] * lu[1] * 4, lu[:2])


def illisible(donnees):
    try:
        logo.lire_png(donnees)
        return False
    except logo.Illisible:
        return True


bon = png_essai(L, H, 6, 8, [couleurs[y * L * 4:(y + 1) * L * 4] for y in range(H)])
check('logo : fichier refusé proprement s\'il n\'est pas un PNG, s\'il est tronqué ou abîmé',
      illisible(b'GIF89a' + bytes(40)) and illisible(b'') and illisible(bon[:60]) and illisible(bon[:40] + bytes(len(bon) - 40))
      and illisible(b'\x89PNG\r\n\x1a\n'))
check('logo : PNG entrelacé ou démesuré laissé de côté (sans rien décompresser)',
      illisible(png_essai(L, H, 6, 8, [couleurs[y * L * 4:(y + 1) * L * 4] for y in range(H)], entrelace=1))
      and illisible(png_essai(100000, 100000, 6, 8, [bytes(8)])) and illisible(png_essai(L, H + 3, 6, 8, [couleurs[:L * 4]])))


def dessin(largeur, hauteur, fond, x, y, lw, lh, point):
    """Image unie (fond) portant un rectangle (point) : quatre octets par point."""
    lignes = []
    for j in range(hauteur):
        ligne = bytearray(bytes(fond) * largeur)
        if y <= j < y + lh:
            ligne[x * 4:(x + lw) * 4] = bytes(point) * lw
        lignes.append(bytes(ligne))
    return png_essai(largeur, hauteur, 6, 8, lignes, (4, 1, 2))


BLEU, VIDE = (30, 79, 163, 255), (0, 0, 0, 0)
marges = dessin(60, 40, VIDE, 15, 12, 20, 8, BLEU)
r = logo.preparer(marges)
points = logo.lire_png(r['png'])
check('logo : les marges vides sont retirées (60 × 40 → 20 × 8, le dessin seul)',
      (r['largeur'], r['hauteur'], r['origine'], r['transparent']) == (20, 8, (60, 40), True) and points[:2] == (20, 8), r)
check('logo : un logo foncé est passé en clair, sans toucher à sa forme',
      r['fonce'] and r['clair'] and set(bytes(points[2][i:i + 4]) for i in range(0, 640, 4)) == {bytes(logo.CLAIR) + b'\xff'}, r)
r = logo.preparer(marges, clair=False)
check('logo : sur demande, il garde ses couleurs et n\'est que recadré',
      r['fonce'] and not r['clair'] and logo.lire_png(r['png'])[2] == bytearray(bytes(BLEU) * 160), r)
check('logo : un logo déjà préparé n\'est plus modifié', logo.preparer(logo.preparer(marges)['png'])['png'] is None)
r = logo.preparer(dessin(30, 10, (241, 233, 219, 255), 0, 0, 30, 10, (241, 233, 219, 255)))
check('logo : une image unie est gardée entière', (r['largeur'], r['hauteur'], r['png']) == (30, 10, None), r)
r = logo.preparer(dessin(40, 30, VIDE, 0, 0, 40, 30, (241, 233, 219, 255)))
check('logo : un logo clair et bien cadré est laissé tel quel', (r['fonce'], r['clair'], r['png']) == (False, False, None), r)
r = logo.preparer(dessin(50, 40, (255, 255, 255, 255), 10, 15, 20, 5, (0, 0, 0, 255)))
check('logo : une image à fond plein est recadrée à son dessin, jamais passée en clair',
      (r['largeur'], r['hauteur'], r['transparent'], r['fonce'], r['clair']) == (20, 5, False, False, False)
      and logo.lire_png(r['png'])[2] == bytearray(b'\x00\x00\x00\xff' * 100), r)
r = logo.preparer(dessin(50, 40, VIDE, 10, 15, 20, 5, (30, 79, 163, 12)))
check('logo : des points presque invisibles ne comptent pas comme du dessin', (r['largeur'], r['hauteur'], r['png']) == (50, 40, None), r)


# ── Logo de la signature des e-mails : fond blanc, 400 × 120 au plus, logo clair repassé en olive ──
BLANC_OPAQUE = bytes((255, 255, 255, 255))


def couleurs(png):
    largeur, hauteur, pts = logo.lire_png(png)
    return largeur, hauteur, {bytes(pts[i:i + 4]) for i in range(0, len(pts), 4)}


png, l, h = logo.pour_courriel(marges)                      # bleu, fond transparent, avec des marges
check('logo des e-mails : recadré, couleurs gardées, posé sur du blanc (plus aucune transparence)',
      (l, h) == (20, 8) and couleurs(png) == (20, 8, {bytes(BLEU)}), couleurs(png))
def cadre_vide(largeur, hauteur, x, y, lw, lh, point):
    """Fond transparent portant un cadre de 2 points d'épaisseur, vide au milieu, comme les lettres d'un logo."""
    lignes = []
    for j in range(hauteur):
        ligne = bytearray(bytes(VIDE) * largeur)
        if y <= j < y + 2 or y + lh - 2 <= j < y + lh:
            ligne[x * 4:(x + lw) * 4] = bytes(point) * lw
        elif y <= j < y + lh:
            ligne[x * 4:(x + 2) * 4] = bytes(point) * 2
            ligne[(x + lw - 2) * 4:(x + lw) * 4] = bytes(point) * 2
        lignes.append(bytes(ligne))
    return png_essai(largeur, hauteur, 6, 8, lignes)


clair = logo.preparer(cadre_vide(40, 20, 5, 4, 30, 12, BLEU))     # la version passée en clair pour l'olive des documents
png, l, h = logo.pour_courriel(clair['png'])
check('logo des e-mails : un logo clair (celui des documents) est repassé en olive, sinon invisible sur du blanc',
      clair['clair'] and couleurs(png) == (30, 12, {bytes(logo.OLIVE) + b'\xff', BLANC_OPAQUE}), couleurs(png))
png, l, h = logo.pour_courriel(dessin(4, 2, (0, 0, 0, 128), 0, 0, 4, 2, (0, 0, 0, 128)))
check('logo des e-mails : un point à moitié transparent est mêlé au blanc', couleurs(png)[2] == {bytes((127, 127, 127, 255))}, couleurs(png))
BLANC, ROUGE = bytes((255, 255, 255, 255)), bytes((200, 30, 30, 255))
grand = png_essai(900, 250, 6, 8, [BLANC * 100 + ROUGE * 700 + BLANC * 100 if 25 <= y < 225 else BLANC * 900 for y in range(250)])
png, l, h = logo.pour_courriel(grand)
check('logo des e-mails : une grande image est recadrée puis réduite pour tenir dans 400 × 120 (700 × 200 → 350 × 100)',
      (l, h) == (350, 100) and couleurs(png) == (350, 100, {ROUGE}) and len(png) < 5000, (l, h, len(png)))
check('logo des e-mails : affiché à 200 × 60 au plus, proportions gardées',
      'width="200" height="60"' in courriel.page_html('x', '', 'c', 400, 120)
      and 'width="180" height="60"' in courriel.page_html('x', '', 'c', 300, 100)
      and 'width="20" height="8"' in courriel.page_html('x', '', 'c', 20, 8))

# ── Courriel : signature et logo à la fin du message (faux serveur local) ──
import email
import email.policy
import socket
from aiosmtpd.controller import Controller


class Boite:
    def __init__(self):
        self.recus = []

    async def handle_DATA(self, serveur, session, enveloppe):
        self.recus.append(enveloppe)
        return '250 OK'


with socket.socket() as s:
    s.bind(('127.0.0.1', 0))
    port_sig = s.getsockname()[1]
boite_sig = Boite()
ctl = Controller(boite_sig, hostname='127.0.0.1', port=port_sig)
ctl.start()
try:
    cfg = {'host': '127.0.0.1', 'port': port_sig, 'securite': 'aucune', 'expediteur': 'f@exemple.tn', 'nom': 'D-Technology'}
    joint = [('f.pdf', b'%PDF-1.4 essai', 'application/pdf')]
    courriel.envoyer(cfg, ['c@exemple.tn'], 'Facture', 'Bonjour,\n\nCordialement,', pieces=joint,
                     signature={'texte': 'Prénom Nom\nTél. : 71 000 000', 'logo': None})
    m = email.message_from_bytes(boite_sig.recus[-1].content, policy=email.policy.default)
    corps = m.get_body(('plain',)).get_content().replace('\r\n', '\n')      # fins de ligne telles que reçues par SMTP
    check('signature sans logo : ajoutée sous le message, e-mail en texte seul, PDF toujours joint',
          corps.endswith('Cordialement,\n\nPrénom Nom\nTél. : 71 000 000\n') and m.get_body(('html',)) is None
          and [p.get_filename() for p in m.iter_attachments()] == ['f.pdf'], corps)
    png, l, h = logo.pour_courriel(marges)
    courriel.envoyer(cfg, ['c@exemple.tn'], 'Facture', 'Bonjour <b>client</b>,\n\nCordialement,', pieces=joint,
                     signature={'texte': 'Prénom Nom', 'logo': (png, l, h)})
    m = email.message_from_bytes(boite_sig.recus[-1].content, policy=email.policy.default)
    images = [p for p in m.walk() if p.get_content_type() == 'image/png']
    page = m.get_body(('html',)).get_content()
    cid = images[0]['Content-ID'].strip('<>') if images else '?'
    check('signature avec logo : version HTML (texte échappé, signature, logo joint et appelé par son « cid »)',
          len(images) == 1 and images[0].get_content() == png and images[0].get_content_disposition() == 'inline'
          and f'src="cid:{cid}"' in page and 'Bonjour &lt;b&gt;client&lt;/b&gt;,<br>' in page and 'Prénom Nom</div>' in page
          and 'width="20" height="8"' in page and 'alt="D-Technology"' in page, page[:600])
    corps = m.get_body(('plain',)).get_content().replace('\r\n', '\n')
    check('signature avec logo : le texte seul reste là pour les messageries sans HTML', corps.endswith('Cordialement,\n\nPrénom Nom\n'), corps)
    check('signature avec logo : structure standard (mixte > alternative > lié), le PDF reste la seule pièce jointe',
          m.get_content_type() == 'multipart/mixed' and [p.get_content_type() for p in m.iter_parts()] == ['multipart/alternative', 'application/pdf']
          and [p.get_content_type() for p in m.get_payload()[0].iter_parts()] == ['text/plain', 'multipart/related']
          and [p.get_filename() for p in m.iter_attachments()] == ['f.pdf'], [p.get_content_type() for p in m.walk()])
finally:
    ctl.stop()

print('\nÉCHECS :', fails if fails else 'aucun')
sys.exit(1 if fails else 0)
