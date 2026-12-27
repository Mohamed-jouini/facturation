"""Faux « pdftoppm » pour les tests (test_lecture.py) : poppler n'est pas exigé sur le poste.

Appelé comme le vrai (… -singlefile [-gray -png | -jpeg …] entree.pdf base), il écrit « base.png » ou « base.jpg » —
quelques octets qui commencent comme une image — et note chaque appel dans appels.jsonl, à côté de lui.
La consigne (consigne.json) {"echec_pdf": true} le fait échouer.
"""
import json
import os
import sys

ICI = os.path.dirname(os.path.abspath(__file__))

try:
    with open(os.path.join(ICI, 'consigne.json'), encoding='utf-8') as f:
        consigne = json.load(f)
except OSError:
    consigne = {}
with open(os.path.join(ICI, 'appels.jsonl'), 'a', encoding='utf-8') as f:
    f.write(json.dumps({'outil': 'pdftoppm', 'args': sys.argv[1:], 'env': sorted(os.environ), 'dossier': os.getcwd()}) + '\n')

if sys.argv[1:] == ['-v']:
    sys.stderr.write('pdftoppm version 25.03.0\nCopyright 2005-2025 The Poppler Developers - http://poppler.freedesktop.org\n')
elif consigne.get('echec_pdf'):
    sys.stderr.write('Syntax Error: Document stream is empty\n')
    sys.exit(1)
else:
    jpeg = '-jpeg' in sys.argv
    page = sys.argv[sys.argv.index('-f') + 1]
    with open(sys.argv[-1] + ('.jpg' if jpeg else '.png'), 'wb') as f:
        f.write((b'\xff\xd8\xff\xe0' if jpeg else b'\x89PNG\r\n\x1a\n') + f'image de la page {page} '.encode() * 12)
