#!/usr/bin/env python3
"""Relances automatiques des factures impayées, société par société.

    python relances.py            une passe tout de suite, puis fin
    python relances.py --boucle   service : une passe par jour, à partir de 8 h

Chaque société règle ses propres relances (délai après l'échéance, intervalle, nombre maximal,
serveur d'envoi) dans Paramètres → E-mail. Rien n'est envoyé pour une société tant qu'elle ne les
a pas activées. Les sociétés suspendues sont ignorées.
"""
import sys
import time
from datetime import date, datetime

import app as A
from vues_courriel import executer_relances

HEURE_DEBUT, HEURE_FIN = 8, 19       # pas de relance envoyée la nuit


def societes_actives():
    with A.connect() as c:
        return [r['code'] for r in
                c.execute("SELECT code FROM public.espaces WHERE actif ORDER BY id").fetchall()]


def passe_societe(code):
    """Exécute la passe d'une société dans sa propre connexion et renvoie son bilan."""
    with A.app.app_context():
        try:
            if not A.ouvrir_espace(code):
                return {'envoyees': 0, 'erreurs': 0, 'message': 'données absentes, société ignorée.'}
            bilan = executer_relances()
            A.db().commit()
            return bilan
        finally:
            A._close(None)


def passe():
    """Une passe pour chaque société active. Renvoie la liste [(code, bilan), …].

    La panne d'une société (serveur d'envoi injoignable, par exemple) n'arrête pas les suivantes.
    """
    bilans = []
    for code in societes_actives():
        try:
            bilan = passe_societe(code)
        except Exception as e:
            bilan = {'envoyees': 0, 'erreurs': 1, 'message': f'passe interrompue : {e!r}'}
        bilans.append((code, bilan))
    return bilans


def resume(bilans):
    return '\n'.join(f"{code} : {b['message']}" for code, b in bilans) or 'Aucune société active.'


def boucle():
    dernier = None
    print('[relances] service démarré', flush=True)
    while True:
        maintenant = datetime.now()
        if HEURE_DEBUT <= maintenant.hour < HEURE_FIN and dernier != date.today():
            try:
                for code, bilan in passe():
                    print(f"[relances] {maintenant:%Y-%m-%d %H:%M} — {code} : {bilan['message']}", flush=True)
                dernier = date.today()
            except Exception as e:           # la base peut être momentanément indisponible
                print(f'[relances] passe interrompue : {e!r}', flush=True)
        time.sleep(900)


if __name__ == '__main__':
    if '--boucle' in sys.argv[1:]:
        boucle()
    else:
        print(resume(passe()))
