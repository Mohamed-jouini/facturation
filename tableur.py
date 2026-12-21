"""Exports pour le comptable : classeur Excel (.xlsx) ou fichier CSV lisible par Excel.

Une « feuille » est un dictionnaire :
    {'titre': 'Journal des ventes', 'entetes': [...], 'lignes': [[...], ...], 'total': [...] ou None}
Les cellules sont des nombres, des dates, du texte ou None.
"""
import csv
import io
import re
from datetime import date, datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

# Un texte commençant par l'un de ces caractères serait interprété comme une formule par Excel
DANGEREUX = ('=', '+', '-', '@', '\t', '\r')
FORMAT_MONTANT = '#,##0.000'
FORMAT_DATE = 'DD/MM/YYYY'


def _cellule(ws, ligne, col, valeur, gras=False):
    c = ws.cell(row=ligne, column=col)
    if valeur is None:
        pass
    elif isinstance(valeur, bool):
        c.value = 'Oui' if valeur else 'Non'
    elif isinstance(valeur, (int, float)):
        c.value = valeur
        if isinstance(valeur, float):
            c.number_format = FORMAT_MONTANT
    elif isinstance(valeur, (date, datetime)):
        c.value = valeur
        c.number_format = FORMAT_DATE
    else:
        c.value = str(valeur)
        c.data_type = 's'            # toujours du texte : aucune formule ne peut être injectée
    if gras:
        c.font = Font(bold=True)
    return c


def _largeur(valeur):
    if isinstance(valeur, float):
        return len(f'{valeur:,.3f}')
    if isinstance(valeur, (date, datetime)):
        return 10
    return len(str(valeur)) if valeur is not None else 0


def classeur_xlsx(feuilles):
    """Classeur Excel : une feuille par élément, en-têtes figés, montants et dates typés."""
    wb = Workbook()
    wb.remove(wb.active)
    entete_fond = PatternFill('solid', fgColor='3A4030')
    for f in feuilles:
        titre = re.sub(r'[\[\]:*?/\\]', ' ', f['titre'])[:31] or 'Feuille'
        ws = wb.create_sheet(titre)
        largeurs = [len(str(e)) for e in f['entetes']]
        for col, e in enumerate(f['entetes'], 1):
            c = _cellule(ws, 1, col, e)
            c.font = Font(bold=True, color='FFFFFF')
            c.fill = entete_fond
            c.alignment = Alignment(vertical='center', wrap_text=True)
        n = 1
        for ligne in f['lignes']:
            n += 1
            for col, v in enumerate(ligne, 1):
                _cellule(ws, n, col, v)
                largeurs[col - 1] = max(largeurs[col - 1], _largeur(v))
        if f.get('total'):
            n += 1
            for col, v in enumerate(f['total'], 1):
                _cellule(ws, n, col, v, gras=True)
                largeurs[col - 1] = max(largeurs[col - 1], _largeur(v))
        for col, largeur in enumerate(largeurs, 1):
            ws.column_dimensions[get_column_letter(col)].width = min(60, max(8, largeur + 2))
        ws.freeze_panes = 'A2'
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _texte_csv(valeur):
    if valeur is None:
        return ''
    if isinstance(valeur, bool):
        return 'Oui' if valeur else 'Non'
    if isinstance(valeur, float):
        return f'{valeur:.3f}'.replace('.', ',')        # virgule décimale : Excel en français
    if isinstance(valeur, int):
        return str(valeur)
    if isinstance(valeur, (date, datetime)):
        return valeur.strftime('%d/%m/%Y')
    s = str(valeur).replace('\r', ' ').replace('\n', ' ')
    return "'" + s if s.startswith(DANGEREUX) else s


def fichier_csv(feuille):
    """CSV pour Excel en français : UTF-8 avec marque d'ordre, séparateur « ; », virgule décimale."""
    out = io.StringIO(newline='')
    w = csv.writer(out, delimiter=';', quoting=csv.QUOTE_MINIMAL, lineterminator='\r\n')
    w.writerow([_texte_csv(e) for e in feuille['entetes']])
    for ligne in feuille['lignes']:
        w.writerow([_texte_csv(v) for v in ligne])
    if feuille.get('total'):
        w.writerow([_texte_csv(v) for v in feuille['total']])
    return ('﻿' + out.getvalue()).encode('utf-8')
