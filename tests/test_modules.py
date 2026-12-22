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
attendu = {'logo-clair.png': (None, 256), 'logo-fonce.png': (None, 256), 'favicon.png': (64, 64), 'icone-192.png': (192, 192)}
mauvais = []
for nom, (largeur, hauteur) in attendu.items():
    try:
        with open(os.path.join(RACINE, 'static', nom), 'rb') as f:
            debut = f.read(26)
        w, h = struct.unpack('>II', debut[16:24])
        # en-tête PNG, taille prévue, et couleurs avec transparence (type 6)
        if debut[:8] != b'\x89PNG\r\n\x1a\n' or h != hauteur or (largeur and w != largeur) or debut[25] != 6:
            mauvais.append((nom, w, h, debut[25]))
    except OSError as e:
        mauvais.append((nom, str(e)))
check('logo : les quatre fichiers sont des PNG à fond transparent, à la bonne taille', mauvais == [], mauvais)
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

print('\nÉCHECS :', fails if fails else 'aucun')
sys.exit(1 if fails else 0)
