"""Faux « tesseract » pour les tests (test_lecture.py) : aucun lecteur de caractères n'est exigé sur le poste.

Il répond comme le vrai à ce que lecture.py lui demande, d'après la consigne écrite à côté de lui (consigne.json) :
    {"sorties": {"3": "chemin d'une sortie tsv", "6": …}, "langues": […], "lent": secondes, "echec": true}
et note chaque appel dans appels.jsonl : ses arguments, les noms des variables de son environnement, son dossier.
"""
import json
import os
import sys
import time

ICI = os.path.dirname(os.path.abspath(__file__))
ENTETE = 'level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n'

try:
    with open(os.path.join(ICI, 'consigne.json'), encoding='utf-8') as f:
        consigne = json.load(f)
except OSError:
    consigne = {}
with open(os.path.join(ICI, 'appels.jsonl'), 'a', encoding='utf-8') as f:
    f.write(json.dumps({'outil': 'tesseract', 'args': sys.argv[1:], 'env': sorted(os.environ), 'dossier': os.getcwd()}) + '\n')

if '--version' in sys.argv:
    print('tesseract 5.5.0\n leptonica-1.84.1\n  libjpeg 6b (libjpeg-turbo 2.1.5) : libpng 1.6.48 : libtiff 4.7.0 : zlib 1.3.1')
elif '--list-langs' in sys.argv:
    langues = consigne.get('langues', ['eng', 'fra', 'osd'])
    print(f'List of available languages in "/usr/share/tesseract-ocr/5/tessdata/" ({len(langues)}):')
    print('\n'.join(langues))
else:
    time.sleep(consigne.get('lent', 0))
    if consigne.get('echec'):
        sys.stderr.write('Error in pixReadStream: Unknown format: no pix returned\nError during processing.\n')
        sys.exit(1)
    sortie = consigne.get('sorties', {}).get(sys.argv[sys.argv.index('--psm') + 1], '')
    sys.stdout.reconfigure(encoding='utf-8', newline='\n')
    sys.stdout.write(ENTETE)
    if sortie:
        with open(sortie, encoding='utf-8') as f:
            sys.stdout.write(f.read())
