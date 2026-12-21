"""Contrôle des fichiers envoyés : le type est lu dans le contenu, jamais déduit du nom."""
import os
import re

# (premiers octets, extension, type MIME)
SIGNATURES = [
    (b'%PDF-', 'pdf', 'application/pdf'),
    (b'\x89PNG\r\n\x1a\n', 'png', 'image/png'),
    (b'\xff\xd8\xff', 'jpg', 'image/jpeg'),
    (b'GIF87a', 'gif', 'image/gif'),
    (b'GIF89a', 'gif', 'image/gif'),
]


def type_fichier(debut):
    """(extension, type MIME) d'un PDF ou d'une image, d'après ses premiers octets ; None sinon."""
    for signature, ext, mime in SIGNATURES:
        if debut.startswith(signature):
            return ext, mime
    if debut[:4] == b'RIFF' and debut[8:12] == b'WEBP':
        return 'webp', 'image/webp'
    return None


def type_image(debut):
    """Extension d'une image (png, jpg, gif, webp) ; None pour tout autre fichier, PDF compris."""
    t = type_fichier(debut)
    return t[0] if t and t[1].startswith('image/') else None


def nom_propre(nom, ext):
    """Nom de fichier sans chemin ni caractère de contrôle, avec la bonne extension."""
    nom = os.path.basename((nom or '').replace('\\', '/'))
    nom = re.sub(r'[\x00-\x1f\x7f<>:"|?*]', '', nom).strip(' .')
    base = re.sub(r'\.[A-Za-z0-9]{1,5}$', '', nom)[:100].strip(' .') or 'piece'
    return f'{base}.{ext}'


def taille_lisible(octets):
    if octets >= 1024 * 1024:
        return f'{octets / 1024 / 1024:.1f} Mo'
    return f'{max(1, round(octets / 1024))} Ko'
