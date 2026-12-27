#!/usr/bin/env python3
"""Lance toutes les suites de tests et affiche un bilan.

    python tests/lancer.py            toutes les suites
    python tests/lancer.py app        seulement les suites dont le nom contient « app »

Préparation (une fois) :  pip install -r requirements.txt -r tests/requirements.txt
Les tests démarrent leur propre PostgreSQL jetable ; rien n'est installé ni modifié ailleurs.
Les PDF sont fabriqués avec Chrome, Edge ou Chromium s'il y en a un sur la machine.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time

ICI = os.path.dirname(os.path.abspath(__file__))
RACINE = os.path.dirname(ICI)
SUITES = [
    ('test_modules.py', 'PDF, Excel, CSV, fichiers, e-mail (modules seuls)'),
    ('test_app.py', 'parcours de base : factures, avoirs, achats, TVA'),
    ('test_users.py', 'comptes, rôles et sécurité'),
    ('test_espaces.py', 'plusieurs sociétés : console, séparation des données, restauration'),
    ('test_migration.py', "reprise de l'ancienne base SQLite"),
    ('test_fonctions.py', 'retenues, règlements, exports, bons, pièces, e-mails'),
    ('test_lecture.py', "factures d'achat scannées : lecture, analyse, saisie vérifiée"),
    ('test_ecran.py', 'affichage téléphone, tablette et ordinateur dans un vrai navigateur'),
]


def lancer(commande, **kw):
    env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUTF8='1')
    p = subprocess.run(commande, cwd=ICI, capture_output=True, text=True, encoding='utf-8',
                       errors='replace', env=env, **kw)
    sortie = p.stdout + p.stderr
    return p.returncode, sortie.count('\nOK ') + sortie.startswith('OK '), sortie


filtre = sys.argv[1] if len(sys.argv) > 1 else ''
bilan, total, echecs = [], 0, 0
for fichier, description in SUITES:
    if filtre not in fichier:
        continue
    debut = time.time()
    code, nb, sortie = lancer([sys.executable, fichier])
    rates = [l for l in sortie.splitlines() if l.startswith('FAIL')]
    total += nb
    echecs += len(rates) + (1 if code and not rates else 0)
    bilan.append((fichier, description, nb, code, time.time() - debut))
    for l in rates:
        print(f'  {fichier}: {l}')
    if code and not rates:
        print(f'  {fichier}: arrêt anormal\n' + '\n'.join(sortie.splitlines()[-12:]))

if 'sauvegarde' in filtre or not filtre:
    bash = shutil.which('bash')
    if bash and shutil.which('gpg'):
        debut = time.time()
        travail = tempfile.mkdtemp(prefix='facturna-sauvegarde-')
        if os.name == 'nt':                      # Git Bash attend des chemins de type /c/…
            conv = lambda c: subprocess.run(['cygpath', '-u', c], capture_output=True, text=True).stdout.strip() or c
        else:
            conv = lambda c: c
        code, nb, sortie = lancer([bash, 'essai_sauvegarde.sh', conv(RACINE), conv(os.path.join(travail, 'essai'))])
        rates = [l for l in sortie.splitlines() if l.startswith('FAIL')]
        total += nb
        echecs += len(rates) + (1 if code and not rates else 0)
        bilan.append(('essai_sauvegarde.sh', 'sauvegarde chiffrée et restauration', nb, code, time.time() - debut))
        for l in rates:
            print(f'  essai_sauvegarde.sh: {l}')
        shutil.rmtree(travail, ignore_errors=True)
    else:
        print('  (essai_sauvegarde.sh ignoré : bash ou gpg absent)')

print()
for fichier, description, nb, code, duree in bilan:
    print(f"{'OK  ' if code == 0 else 'FAIL'} {fichier:22} {nb:4d} contrôles  {duree:5.0f} s   {description}")
print(f"\n{total} contrôles réussis, {echecs} échec(s).")
sys.exit(1 if echecs else 0)
