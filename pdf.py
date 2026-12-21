"""HTML → PDF avec Chromium sans interface.

Le PDF est produit par le même moteur que l'impression du navigateur : la facture envoyée par
e-mail est donc identique à celle que l'on imprime depuis l'écran.
"""
import os
import pathlib
import shutil
import subprocess
import tempfile


class PdfIndisponible(RuntimeError):
    """La génération du PDF a échoué (navigateur absent, délai dépassé…)."""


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
    return data
