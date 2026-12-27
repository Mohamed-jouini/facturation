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

# ── Factures d'achat scannées : ce que le serveur doit contenir pour les lire ──
check("scans : Tesseract, sa langue française et poppler sont installés dans l'image Docker",
      re.search(r'apt-get install[^&]*\btesseract-ocr\b[^&]*\btesseract-ocr-fra\b[^&]*\bpoppler-utils\b', docker, re.S) is not None)
check('scans : pypdf fait partie de ce que le serveur installe (plus seulement des tests)',
      re.search(r'^pypdf\b', io.open(os.path.join(RACINE, 'requirements.txt'), encoding='utf-8').read(), re.M) is not None)
check("scans : les modules de lecture partent dans l'image avec les autres", 'COPY --chown=facturna:facturna *.py ./' in docker
      and all(os.path.isfile(os.path.join(RACINE, f)) for f in ('lecture.py', 'facture_lue.py', 'vues_scans.py')))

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
check('logo des e-mails : affiché à 200 × 60 au plus sous la signature, à 170 × 60 au plus à sa gauche, proportions gardées',
      'width="200" height="60"' in courriel.bloc_signature([], ('cid:c', 400, 120), 'dessous')
      and 'width="180" height="60"' in courriel.bloc_signature([], ('cid:c', 300, 100), 'dessous')
      and 'width="20" height="8"' in courriel.bloc_signature([], ('cid:c', 20, 8), 'dessous')
      and 'width="170" height="51"' in courriel.bloc_signature(courriel.lignes_texte('x'), ('cid:c', 400, 120), 'gauche')
      and 'width="20" height="8"' in courriel.bloc_signature(courriel.lignes_texte('x'), ('cid:c', 20, 8), 'gauche'))

# ── Signature mise en forme : ce qu'un collage devient (Word / Outlook, page web, zone de saisie de Paramètres) ──
S = courriel.Style
GARAMOND = "Garamond,Georgia,'Times New Roman',serif"
# Presse-papiers de Word / Outlook : un document entier — styles dans l'en-tête, tableau, logo en image locale (et en
# dessin VML dans un commentaire), paragraphes « MsoNormal », espaces insécables
WORD = r'''<html xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office"
xmlns:w="urn:schemas-microsoft-com:office:word" xmlns="http://www.w3.org/TR/REC-html40">
<head>
<meta http-equiv=Content-Type content="text/html; charset=utf-8">
<meta name=Generator content="Microsoft Word 15">
<!--[if gte mso 9]><xml><o:OfficeDocumentSettings><o:AllowPNG/></o:OfficeDocumentSettings></xml><![endif]-->
<style>
<!--
 p.MsoNormal, li.MsoNormal, div.MsoNormal
	{mso-style-unhide:no; margin:0cm; font-size:11.0pt; font-family:"Calibri",sans-serif;}
a:link, span.MsoHyperlink {mso-style-priority:99; color:#0563C1; text-decoration:underline;}
-->
</style>
</head>
<body lang=FR link="#0563C1" vlink="#954F72" style='tab-interval:35.4pt'>
<!--StartFragment-->
<table class=MsoNormalTable border=0 cellspacing=0 cellpadding=0 style='border-collapse:collapse;mso-yfti-tbllook:1184'>
 <tr style='mso-yfti-irow:0;mso-yfti-firstrow:yes;mso-yfti-lastrow:yes'>
  <td width=189 valign=top style='width:141.5pt;padding:0cm 5.4pt 0cm 5.4pt'>
  <p class=MsoNormal><span style='mso-no-proof:yes'><!--[if gte vml 1]><v:shape id="Image_x0020_1" o:spid="_x0000_i1025"
   type="#_x0000_t75" style='width:123.75pt;height:20.25pt;visibility:visible'>
   <v:imagedata src="file:///C:/Users/x/AppData/Local/Temp/msohtmlclip1/01/clip_image001.png" o:title=""/>
  </v:shape><![endif]--><![if !vml]><img width=165 height=27
  src="file:///C:/Users/x/AppData/Local/Temp/msohtmlclip1/01/clip_image002.png" v:shapes="Image_x0020_1"><![endif]></span><o:p></o:p></p>
  </td>
  <td width=415 valign=top style='width:311.5pt;padding:0cm 5.4pt 0cm 5.4pt'>
  <p class=MsoNormal><b><i><span style='font-size:10.0pt;font-family:"Garamond",serif;
  color:#1F3864;mso-fareast-language:FR'>Pr&eacute;nom Nom<o:p></o:p></span></i></b></p>
  <p class=MsoNormal><i><span style='font-size:9.0pt;font-family:"Garamond",serif;
  color:#1F3864'>Sales Manager<o:p></o:p></span></i></p>
  <p class=MsoNormal><i><span style='font-size:9.0pt;font-family:"Garamond",serif;
  color:#1F3864'>Mobile: +216 00 000 000 &#8211; Email:<span style='mso-spacerun:yes'>&nbsp; </span></span></i><span
  class=MsoHyperlink><span style='font-size:9.0pt'><a href="mailto:commercial@exemple.tn">commercial@exemple.tn</a></span></span><o:p></o:p></p>
  </td>
 </tr>
</table>
<p class=MsoNormal><o:p>&nbsp;</o:p></p>
<!--EndFragment-->
</body>
</html>'''
lignes, images = courriel.lire_signature(WORD)
ITALIQUE_BLEU = S(italique=True, couleur='#1f3864', police=GARAMOND, taille='12px')
check('signature collée depuis Word / Outlook : trois lignes ; gras, italique, couleur, police et taille gardés ; tableau, logo et '
      'styles de Word laissés (le logo est signalé)',
      images and lignes == [[('Prénom Nom', S(gras=True, italique=True, couleur='#1f3864', police=GARAMOND, taille='13px'))],
                            [('Sales Manager', ITALIQUE_BLEU)],
                            [('Mobile: +216 00 000 000 – Email:\xa0 ', ITALIQUE_BLEU), ('commercial@exemple.tn', S(taille='12px'))]], lignes)
h = courriel.signature_html(lignes)
check('signature : réécrite de bout en bout (span, b, i, br), sans lien dans la zone de saisie',
      h == (f'<span style="color:#1f3864;font-family:{GARAMOND};font-size:13px"><b><i>Prénom Nom</i></b></span><br>'
            f'<span style="color:#1f3864;font-family:{GARAMOND};font-size:12px"><i>Sales Manager</i></span><br>'
            f'<span style="color:#1f3864;font-family:{GARAMOND};font-size:12px"><i>Mobile: +216 00 000 000 – Email:\xa0 </i></span>'
            '<span style="font-size:12px">commercial@exemple.tn</span>'), h)
check("signature : à l'envoi, l'adresse e-mail écrite devient un lien",
      courriel.signature_html(lignes, liens=True).endswith(
          '<a href="mailto:commercial@exemple.tn"><span style="font-size:12px">commercial@exemple.tn</span></a>'))
check("signature : relue, elle est réécrite à l'identique ; son texte seul suit les mêmes lignes",
      courriel.signature_html(courriel.lire_signature(h)[0]) == h and not courriel.lire_signature(h)[1]
      and courriel.signature_texte(lignes) == 'Prénom Nom\nSales Manager\nMobile: +216 00 000 000 – Email:\xa0 commercial@exemple.tn'
      and courriel.mise_en_forme(lignes))
check("signature collée : dans l'e-mail, sa plus petite taille sert de base (chaque ligne garde l'interligne de son texte) ; "
      "dès qu'un passage n'a pas de taille, c'est celle des messages",
      'font-family:Arial,Helvetica,sans-serif;font-size:12px;line-height:1.4;color:#3A4030">' in courriel.bloc_signature(lignes, ('cid:c', 400, 120), 'gauche')
      and courriel.bloc_signature(lignes, None, 'gauche').startswith('<div style="font-size:12px;line-height:1.4;color:#3A4030">')
      and courriel.bloc_signature(lignes + [[('sans taille', S())]], None).startswith('<div style="font-size:14px;line-height:1.4;color:#3A4030">'))

# Copie depuis une page web : le navigateur écrit les styles calculés dans chaque élément
WEB = ('<meta charset="utf-8"><div style="color: rgb(34, 34, 34); font-family: Arial, Helvetica, sans-serif; font-size: small; '
       'font-style: normal; font-weight: 400; background-color: rgb(255, 255, 255);"><b style="font-weight: 700;">Prénom Nom</b></div>'
       '<div style="color: rgb(34, 34, 34); font-family: Georgia, serif; font-size: 13px;"><i>Directeur commercial</i></div>'
       '<div style="color: rgb(232, 234, 237); font-size: 12pt;">Tél. : 71 000 000 — <a href="https://www.exemple.tn/" '
       'style="color: rgb(17, 85, 204); text-decoration-line: underline;" target="_blank">www.exemple.tn</a> — '
       '<a href="https://exemple.tn/rdv" style="color: rgb(17, 85, 204);">Prendre rendez-vous</a>.</div>')
lignes, images = courriel.lire_signature(WEB)
check('signature collée depuis une page web : styles lus ; police habituelle et couleur trop claire pour un fond blanc non reprises',
      not images and lignes[0] == [('Prénom Nom', S(gras=True, couleur='#222222'))]
      and lignes[1] == [('Directeur commercial', S(italique=True, couleur='#222222', police="Georgia,'Times New Roman',serif", taille='13px'))]
      and lignes[2][0] == ('Tél. : 71 000 000 — ', S(taille='16px')), lignes)
check("signature : un lien dont le texte est l'adresse même se déduit du texte ; un lien au texte libre est gardé",
      lignes[2][1] == ('www.exemple.tn', S(souligne=True, couleur='#1155cc', taille='16px'))
      and lignes[2][3] == ('Prendre rendez-vous', S(couleur='#1155cc', taille='16px', lien='https://exemple.tn/rdv'))
      and '<a href="http://www.exemple.tn"><span style="color:#1155cc;font-size:16px"><u>www.exemple.tn</u></span></a>'
      in courriel.signature_html(lignes, liens=True)
      and courriel.signature_texte(lignes).endswith('— www.exemple.tn — Prendre rendez-vous (https://exemple.tn/rdv).'), lignes[2])
h = courriel.signature_html(lignes)
check("signature d'une page web : relue, réécrite à l'identique", courriel.signature_html(courriel.lire_signature(h)[0]) == h, h)

# Signature copiée depuis Gmail (ou LibreOffice) : l'ancienne balise « font » — couleur, police, taille de 1 à 7
lignes, images = courriel.lire_signature(
    '<div dir="ltr"><table cellspacing="0" cellpadding="0" border="0"><tbody><tr>'
    '<td style="padding-right:12px;vertical-align:middle"><img src="https://exemple.tn/logo.png" width="96" height="28"></td>'
    '<td style="vertical-align:middle"><div><b><i><font color="#1f3864" face="garamond, times new roman, serif">Prénom Nom</font></i></b></div>'
    '<div><i><font color="#1f3864" face="garamond, times new roman, serif" size="1">Sales Manager</font></i></div>'
    '<div><font size="2"><i style="color:rgb(31,56,100);font-family:garamond,&quot;times new roman&quot;,serif">Mobile : +216 00 000 000 – </i>'
    '<a href="mailto:commercial@exemple.tn" target="_blank">commercial@exemple.tn</a></font> <font size="9">x</font><font size="4">y</font></div>'
    '</td></tr></tbody></table></div>')
GARAMOND_GMAIL = "garamond,Georgia,'Times New Roman',serif"
check('signature collée depuis Gmail : couleur, police et taille de la balise « font » lues (taille 1 → 10 px, 2 → 13 px, 4 → 18 px)',
      images and lignes == [[('Prénom Nom', S(gras=True, italique=True, couleur='#1f3864', police=GARAMOND_GMAIL))],
                            [('Sales Manager', S(italique=True, couleur='#1f3864', police=GARAMOND_GMAIL, taille='10px'))],
                            [('Mobile : +216 00 000 000 – ', S(italique=True, couleur='#1f3864', police=GARAMOND_GMAIL, taille='13px')),
                             ('commercial@exemple.tn', S(taille='13px')), (' x', S()), ('y', S(taille='18px'))]], lignes)

# Ce que renvoie la zone de saisie après une frappe : une ligne par « div », « <div><br></div> » pour une ligne vide
lignes, _ = courriel.lire_signature('Prénom Nom<div><b>Service</b> facturation</div><div><br></div><div><br></div>'
                                    '<div>{societe}&nbsp; <i>Tunis</i><br></div><div><br></div>')
check('signature tapée : une ligne par paragraphe, une seule ligne vide de suite, aucune à la fin, espace insécable gardée',
      lignes == [[('Prénom Nom', S())], [('Service', S(gras=True)), (' facturation', S())], [],
                 [('{societe}\xa0 ', S()), ('Tunis', S(italique=True))]]
      and courriel.signature_html(lignes) == 'Prénom Nom<br><b>Service</b> facturation<br><br>{societe}\xa0 <i>Tunis</i>'
      and courriel.signature_texte(lignes) == 'Prénom Nom\nService facturation\n\n{societe}\xa0 Tunis', lignes)
remplie = courriel.remplir_signature(lignes, {'societe': 'Dupont & <Fils>'})
check('signature : {societe} remplacé, le nom échappé comme tout le texte',
      courriel.signature_html(remplie).endswith('Dupont &amp; &lt;Fils&gt;\xa0 <i>Tunis</i>'), courriel.signature_html(remplie))
lignes = courriel.lignes_texte('  Prénom <b>Nom</b> & Cie  \r\n\n\n\nTél.\t: 71 000 000\nwww.exemple.tn, a@b.tn. Voir http://x.tn/a?b=1&c=2.\n\n')
check('signature en texte simple : rien n’est interprété ; adresses de sites et d’e-mail liées à l’envoi, sans la ponctuation qui les suit',
      not courriel.mise_en_forme(lignes) and courriel.signature_texte(lignes) ==
      'Prénom <b>Nom</b> & Cie\n\nTél. : 71 000 000\nwww.exemple.tn, a@b.tn. Voir http://x.tn/a?b=1&c=2.'
      and courriel.signature_html(lignes, liens=True) ==
      'Prénom &lt;b&gt;Nom&lt;/b&gt; &amp; Cie<br><br>Tél. : 71 000 000<br><a href="http://www.exemple.tn">www.exemple.tn</a>, '
      '<a href="mailto:a@b.tn">a@b.tn</a>. Voir <a href="http://x.tn/a?b=1&amp;c=2">http://x.tn/a?b=1&amp;c=2</a>.',
      courriel.signature_html(lignes, liens=True))
check('signature : couleurs, polices et tailles ramenées à une écriture unique',
      [courriel._couleur(v) for v in ('#1F3864', '#abc', 'rgb(31, 56, 100)', 'rgba(31,56,100,0.9)', 'rgba(0,0,0,0)', 'navy', 'white',
                                     '#3A4030', 'windowtext', 'expression(alert(1))')]
      == ['#1f3864', '#aabbcc', '#1f3864', '#1f3864', None, '#000080', '', '', None, None]
      and [courriel._police(v) for v in ('"Garamond",serif', 'Calibri', 'Arial, Helvetica, sans-serif', "'Times New Roman'", 'serif',
                                        '-apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif', 'x;}</style>', 'inherit')]
      == [GARAMOND, 'Calibri,Arial,Helvetica,sans-serif', '', "'Times New Roman',Georgia,serif", "Georgia,'Times New Roman',serif",
          "'Segoe UI',Arial,Helvetica,sans-serif", None, None]
      and [courriel._taille(v) for v in ('10.0pt', '9pt', '13px', '10.5pt', '14px', '2px', '999px', '1.2em', 'small', '12')]
      == ['13px', '12px', '13px', '', '', '9px', '28px', None, None, None])


def conforme(h):
    """Vrai si le HTML d'une signature ne contient que les balises écrites par courriel.py, sous leur seule forme
    permise : tout le reste doit avoir été laissé de côté, ou échappé comme du texte."""
    for balise in re.findall(r'<[^>]*>', h):
        if balise in ('<br>', '<b>', '</b>', '<i>', '</i>', '<u>', '</u>', '</span>', '</a>'):
            continue
        if re.fullmatch(r'<span style="(color:#[0-9a-f]{6})?;?(font-family:[A-Za-z0-9 ,\'\-]+)?;?(font-size:\d{1,2}px)?">', balise):
            continue
        if re.fullmatch(r'<a href="(https?://|mailto:|tel:)[^"<>\s]*">', balise, re.I):
            continue
        return False
    reste = re.sub(r'<[^>]*>', '', h)
    return '<' not in reste and '>' not in reste and '"' not in reste


MASQUE = '<p style="display:none">caché</p><div style="visibility:hidden">caché</div><span style="mso-hide:all">caché</span>x'
HOSTILES = [
    MASQUE, '<script>alert(1)</script>x', '<img src=x onerror=alert(1)>x', '<b onclick="alert(1)" style="x:expression(alert(1))">x</b>',
    '<a href="javascript:alert(1)">x</a>', '<a href="JaVaScRiPt:alert(1)">x</a>', '<a href=" javascript:alert(1)">x</a>',
    '<a href="java\tscript:alert(1)">x</a>', '<a href="data:text/html,<script>alert(1)</script>">x</a>', '<a href="vbscript:x">x</a>',
    '<a href="https://exemple.tn/&quot;onmouseover=&quot;alert(1)">x</a>', "<a href=\"https://exemple.tn/'onmouseover='alert(1)\">x</a>",
    '<a href="https://exemple.tn/" onclick=alert(1) style="position:fixed;top:0;left:0;width:100%;height:100%">clic</a>',
    '<a href="https://ami@pirate.tn/">x</a>', '<a href="//pirate.tn/">x</a>', '<a href="mailto:a@b.tn\r\nBcc:c@d.tn">x</a>',
    '<span style="color:red;background:url(javascript:alert(1))">x</span>', '<span style="font-family:x;}</style><script>alert(1)</script>">x</span>',
    '<span style="font-family:&quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt;">x</span>', '<span style="color:#fff&quot;&gt;&lt;script&gt;">x</span>',
    '<span style="font-size:999999px;position:fixed;display:block">x</span>', '<font color="red&quot; onmouseover=&quot;alert(1)" face="x&quot;&gt;">x</font>',
    '<svg onload=alert(1)><text>x</text></svg>y', '<math><mtext><script>alert(1)</script></mtext></math>y',
    '<iframe srcdoc="<script>alert(1)</script>"></iframe>y', '<object data="x"></object><embed src=x>y', '<style>@import "x";</style>y',
    '<link rel=stylesheet href=x><meta http-equiv=refresh content="0;url=x"><base href="//pirate.tn">y', '<form action=x><input name=a><button>b</button></form>y',
    '<<script>script>alert(1)<</script>/script>', '<scr<script>ipt>alert(1)</scr</script>ipt>', '<!--><script>alert(1)</script>-->x',
    '<![CDATA[<script>alert(1)</script>]]>x', '&lt;script&gt;alert(1)&lt;/script&gt;', '&#60;img src=x onerror=alert(1)&#62;', '\x00<script>alert(1)</script>x',
    '<b><i><u><span style="color:red"><a href="https://exemple.tn">x', '</b></i></span></a></div></table>x', '<a href="https://exemple.tn"><a href="javascript:x">x</a></a>',
    '"><script>alert(1)</script>', "'><img src=x onerror=alert(1)>", '<textarea><b>x</b></textarea><title>t</title>y',
]
sorties = [(source, courriel.signature_html(courriel.remplir_signature(courriel.lire_signature(source)[0], {'societe': '<script>'}), liens=True))
           for source in HOSTILES]
check('signature : aucun contenu hostile ne passe — ni script, ni image, ni attribut, ni adresse « javascript: » ; seules restent '
      'les balises écrites par le logiciel', all(conforme(h) for _, h in sorties), [x for x in sorties if not conforme(x[1])][:3])
check('signature : le contenu masqué ou hors texte (script, style, formulaire, image) est laissé de côté, le texte visible gardé',
      dict(sorties)['<script>alert(1)</script>x'] == 'x' and dict(sorties)['<img src=x onerror=alert(1)>x'] == 'x'
      and dict(sorties)[MASQUE] == 'x' and dict(sorties)['<style>@import "x";</style>y'] == 'y'
      and dict(sorties)['&lt;script&gt;alert(1)&lt;/script&gt;'] == '&lt;script&gt;alert(1)&lt;/script&gt;'
      and dict(sorties)['<a href="javascript:alert(1)">x</a>'] == 'x' and dict(sorties)['<a href="https://ami@pirate.tn/">x</a>'] == 'x',
      [dict(sorties)[source] for source in HOSTILES[:3]])
debut = time.time()
grandes = [courriel.lire_signature(source)[0] for source in ('<b>' * 100000 + 'x' + '</b>' * 100000, '</b>' * 75000, '<div>' * 60000 + 'x',
                                                             'mot ' * 75000, 'a<br>' * 60000, '<a href="' + 'x' * 290000,
                                                             '<!--' + 'x' * 290000, '<p>ligne</p>' * 40)]
check('signature : bornée à 20 lignes et 1 000 caractères, même pour une source énorme ou très emboîtée, lue en quelques secondes',
      all(len(l) <= 20 and sum(len(t) for ligne in l for t, _ in ligne) <= 1000 for l in grandes) and len(grandes[4]) == 20
      and len(grandes[7]) == 20 and sum(len(t) for t, _ in grandes[3][0]) == 999 and time.time() - debut < 15,
      ([len(l) for l in grandes], round(time.time() - debut, 1)))

# Fin d'un e-mail : la signature et le logo, à gauche du texte (tableau) ou dessous
lignes = courriel.lire_signature('<b>Prénom Nom</b><br>Service<br>a@b.tn')[0]
gauche = courriel.bloc_signature(lignes, ('cid:abc', 400, 120), 'gauche', 'Société "X" <Y>')
check('fin des e-mails, logo à gauche : un tableau de deux cases, le logo puis le texte, centrés en hauteur',
      re.fullmatch(r'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="[^"]*"><tr>'
                   r'<td valign="middle" style="[^"]*"><img src="cid:abc" width="170" height="51" alt="Société &quot;X&quot; &lt;Y&gt;" style="[^"]*"></td>'
                   r'<td valign="middle" style="[^"]*font-family:Arial,Helvetica,sans-serif;font-size:14px[^"]*">'
                   r'<b>Prénom Nom</b><br>Service<br><a href="mailto:a@b.tn">a@b.tn</a></td></tr></table>', gauche) is not None, gauche)
dessous = courriel.bloc_signature(lignes, ('cid:abc', 400, 120), 'dessous', 'Société')
check('fin des e-mails, logo dessous : la signature, puis le logo',
      re.fullmatch(r'<div style="[^"]*"><b>Prénom Nom</b><br>Service<br><a href="mailto:a@b.tn">a@b.tn</a></div>'
                   r'<div style="[^"]*"><img src="cid:abc" width="200" height="60" alt="Société" style="[^"]*"></div>', dessous) is not None, dessous)
check('fin des e-mails : sans logo, la signature seule ; sans signature, le logo seul ; sans rien, rien',
      courriel.bloc_signature(lignes, None, 'gauche').startswith('<div ') and '<img' not in courriel.bloc_signature(lignes, None, 'gauche')
      and courriel.bloc_signature([], ('cid:abc', 100, 30), 'gauche').startswith('<div style="margin-top:12px"><img ')
      and courriel.bloc_signature([], None) == '' and courriel.page_html('a < b\nc').count('<br>') == 1
      and 'a &lt; b<br>\nc</div></body></html>' in courriel.page_html('a < b\nc'))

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
                     signature={'texte': 'Prénom Nom', 'logo': (png, l, h), 'position': 'dessous'})
    m = email.message_from_bytes(boite_sig.recus[-1].content, policy=email.policy.default)
    images = [p for p in m.walk() if p.get_content_type() == 'image/png']
    page = m.get_body(('html',)).get_content()
    cid = images[0]['Content-ID'].strip('<>') if images else '?'
    check('signature avec logo dessous : version HTML (texte échappé, signature, logo joint et appelé par son « cid »)',
          len(images) == 1 and images[0].get_content() == png and images[0].get_content_disposition() == 'inline'
          and f'src="cid:{cid}"' in page and 'Bonjour &lt;b&gt;client&lt;/b&gt;,<br>' in page and 'Prénom Nom</div>' in page
          and 'width="20" height="8"' in page and 'alt="D-Technology"' in page and '<table' not in page, page[:600])
    check('signature : une ligne vide la sépare du message, faite de retours à la ligne (respectés par toutes les messageries)',
          'Cordialement,<br><br><div style="font-size:14px;line-height:1.4;color:#3A4030">Prénom Nom</div><div style="margin-top:12px"><img ' in page,
          page[-500:])
    corps = m.get_body(('plain',)).get_content().replace('\r\n', '\n')
    check('signature avec logo : le texte seul reste là pour les messageries sans HTML', corps.endswith('Cordialement,\n\nPrénom Nom\n'), corps)
    check('signature avec logo : structure standard (mixte > alternative > lié), le PDF reste la seule pièce jointe',
          m.get_content_type() == 'multipart/mixed' and [p.get_content_type() for p in m.iter_parts()] == ['multipart/alternative', 'application/pdf']
          and [p.get_content_type() for p in m.get_payload()[0].iter_parts()] == ['text/plain', 'multipart/related']
          and [p.get_filename() for p in m.iter_attachments()] == ['f.pdf'], [p.get_content_type() for p in m.walk()])
    # Signature mise en forme, logo à sa gauche (la place par défaut) : le modèle « logo | nom, fonction, coordonnées »
    riche = courriel.lire_signature('<b><i>Prénom Nom</i></b><div><i>Sales Manager</i></div><div>Mobile : +216 00 000 000 – a@exemple.tn</div>')[0]
    courriel.envoyer(cfg, ['c@exemple.tn'], 'Facture', 'Bonjour,\n\nCordialement,', pieces=joint, signature={'lignes': riche, 'logo': (png, l, h)})
    m = email.message_from_bytes(boite_sig.recus[-1].content, policy=email.policy.default)
    images = [p for p in m.walk() if p.get_content_type() == 'image/png']
    page = m.get_body(('html',)).get_content()
    cid = images[0]['Content-ID'].strip('<>') if images else '?'
    check('signature mise en forme, logo à gauche : un tableau — le logo, puis le nom en gras italique, la fonction, les coordonnées liées',
          len(images) == 1 and f'<td valign="middle" style="padding:0 14px 0 0;vertical-align:middle"><img src="cid:{cid}" width="20" height="8"' in page
          and '<b><i>Prénom Nom</i></b><br><i>Sales Manager</i><br>Mobile : +216 00 000 000 – <a href="mailto:a@exemple.tn">a@exemple.tn</a></td></tr></table>' in page
          and page.index('<img ') < page.index('Prénom Nom') and 'Cordialement,<br><br><table role="presentation"' in page
          and [p.get_content_type() for p in m.get_payload()[0].iter_parts()] == ['text/plain', 'multipart/related'], page[-700:])
    corps = m.get_body(('plain',)).get_content().replace('\r\n', '\n')
    check('signature mise en forme : son texte seul, ligne par ligne, pour les messageries sans HTML',
          corps.endswith('Cordialement,\n\nPrénom Nom\nSales Manager\nMobile : +216 00 000 000 – a@exemple.tn\n'), corps)
    courriel.envoyer(cfg, ['c@exemple.tn'], 'Facture', 'Bonjour,', pieces=joint, signature={'lignes': riche, 'logo': None, 'position': 'gauche'})
    m = email.message_from_bytes(boite_sig.recus[-1].content, policy=email.policy.default)
    page = m.get_body(('html',)).get_content()
    check('signature mise en forme sans logo : version HTML sans image ni tableau, PDF toujours joint',
          not [p for p in m.walk() if p.get_content_type().startswith('image/')] and '<table' not in page and '<img' not in page
          and '<b><i>Prénom Nom</i></b><br>' in page and [p.get_content_type() for p in m.iter_parts()] == ['multipart/alternative', 'application/pdf']
          and [p.get_content_type() for p in m.get_payload()[0].iter_parts()] == ['text/plain', 'text/html']
          and [p.get_filename() for p in m.iter_attachments()] == ['f.pdf'], [p.get_content_type() for p in m.walk()])
finally:
    ctl.stop()

print('\nÉCHECS :', fails if fails else 'aucun')
sys.exit(1 if fails else 0)
