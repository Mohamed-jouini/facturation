"""HTML → PDF avec Chromium sans interface.

Le PDF est produit par le même moteur que l'impression du navigateur : la facture envoyée par
e-mail est donc identique à celle que l'on imprime depuis l'écran.
"""
import os
import pathlib
import re
import shutil
import subprocess
import tempfile


class PdfIndisponible(RuntimeError):
    """La génération du PDF a échoué (navigateur absent, délai dépassé…)."""


A4 = (595.276, 841.89)            # 210 × 297 mm, en points (72 par pouce)
# La même taille, de la plus précise à la plus courte : on écrit la première qui tient à la place de l'ancienne
ECRITURES_A4 = (b'595.276 841.89', b'595.28 841.89', b'595.3 841.9', b'595 842')
RE_TAILLE_PAGE = re.compile(rb'/MediaBox \[0 0 ([0-9.]+) ([0-9.]+)\]')


def format_exact(data):
    """Donne à chaque page A4 d'un PDF sa taille exacte : 210 × 297 mm.

    Chromium compte la feuille en points entiers : il écrit 594,96 × 841,92 points (209,89 × 297,01 mm), et un
    lecteur de PDF annonce alors « 209,9 × 297,0 mm » au lieu du format A4. La taille de chaque page est réécrite.
    Le nouveau texte occupe exactement la place de l'ancien (complété par des espaces), pour que la table des
    adresses, à la fin du fichier, reste juste. Une page d'un autre format n'est pas touchée.

    Le contenu n'est pas déplacé : une page de plus de 210 × 297 mm perd ce qui dépasse à droite et en haut,
    soit un centième de millimètre avec la feuille « A4 » du navigateur.
    """
    def exacte(m):
        largeur, hauteur = float(m.group(1)), float(m.group(2))
        if abs(largeur - A4[0]) > 1.5 or abs(hauteur - A4[1]) > 1.5:
            return m.group(0)
        for ecriture in ECRITURES_A4:
            nouveau = b'/MediaBox [0 0 ' + ecriture
            if len(nouveau) < len(m.group(0)):
                return nouveau.ljust(len(m.group(0)) - 1) + b']'
        return m.group(0)
    return RE_TAILLE_PAGE.sub(exacte, data)


NOMS = ('chromium', 'chromium-browser', 'google-chrome', 'google-chrome-stable', 'chrome', 'msedge')
CHEMINS_WINDOWS = (
    r'C:\Program Files\Google\Chrome\Application\chrome.exe',
    r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
    r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
    r'C:\Program Files\Microsoft\Edge\Application\msedge.exe',
)


def navigateur():
    """Chemin du navigateur utilisé, ou None. La variable CHROMIUM_BIN a priorité."""
    force = os.environ.get('CHROMIUM_BIN')
    if force:
        return force if os.path.isfile(force) else shutil.which(force)
    for nom in NOMS:
        chemin = shutil.which(nom)
        if chemin:
            return chemin
    if os.name == 'nt':
        for chemin in CHEMINS_WINDOWS:
            if os.path.isfile(chemin):
                return chemin
    return None


def disponible():
    return navigateur() is not None


def html_vers_pdf(html, delai=60):
    """Rend une page HTML autonome en PDF et renvoie ses octets."""
    exe = navigateur()
    if not exe:
        raise PdfIndisponible("Chromium n'est pas installé sur le serveur.")
    with tempfile.TemporaryDirectory(prefix='facturna-pdf-', ignore_cleanup_errors=True) as tmp:
        source = os.path.join(tmp, 'document.html')
        sortie = os.path.join(tmp, 'document.pdf')
        with open(source, 'w', encoding='utf-8') as f:
            f.write(html)
        commande = [
            exe, '--headless', '--disable-gpu', '--hide-scrollbars',
            '--disable-extensions', '--disable-background-networking', '--disable-sync',
            '--no-first-run', '--no-default-browser-check',
            '--no-pdf-header-footer', '--print-to-pdf-no-header',
            f'--user-data-dir={os.path.join(tmp, "profil")}',
            f'--print-to-pdf={sortie}',
        ]
        if os.name != 'nt':
            # Dans un conteneur sans privilèges, le bac à sable de Chromium ne peut pas démarrer
            commande += ['--no-sandbox', '--disable-dev-shm-usage']
        commande.append(pathlib.Path(source).as_uri())
        env = dict(os.environ, HOME=tmp, XDG_CONFIG_HOME=tmp, XDG_CACHE_HOME=tmp)
        try:
            r = subprocess.run(commande, capture_output=True, timeout=delai, env=env)
        except subprocess.TimeoutExpired:
            raise PdfIndisponible(f'le navigateur n\'a pas répondu en {delai} secondes.') from None
        except OSError as e:
            raise PdfIndisponible(f'impossible de lancer le navigateur ({e}).') from None
        if not os.path.isfile(sortie) or os.path.getsize(sortie) < 200:
            detail = (r.stderr or b'').decode('utf-8', 'replace').strip().splitlines()[-1:] or ['']
            raise PdfIndisponible(f'le navigateur n\'a produit aucun fichier. {detail[0][:200]}')
        with open(sortie, 'rb') as f:
            data = f.read()
    if not data.startswith(b'%PDF-'):
        raise PdfIndisponible('le fichier produit n\'est pas un PDF.')
    return format_exact(data)
