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
check('PDF : format A4 (595 x 842 pt)', abs(float(box.width) - 595.3) < 1.5 and abs(float(box.height) - 841.9) < 1.5, (box.width, box.height))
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

print('\nÉCHECS :', fails if fails else 'aucun')
sys.exit(1 if fails else 0)
