"""Contrôle des fichiers envoyés : le type est lu dans le contenu, jamais déduit du nom."""
import os
import re
import struct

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


def taille_image(donnees):
    """(largeur, hauteur) en points d'une image PNG, JPEG, GIF ou WEBP, lues dans son en-tête ; None si elles n'y
    sont pas. Sert à estimer la finesse d'un scan (voir lecture.py), sans bibliothèque d'images."""
    d = donnees
    try:
        if d[:8] == b'\x89PNG\r\n\x1a\n' and d[12:16] == b'IHDR':
            return struct.unpack('>II', d[16:24])
        if d[:6] in (b'GIF87a', b'GIF89a'):
            return struct.unpack('<HH', d[6:10])
        if d[:4] == b'RIFF' and d[8:12] == b'WEBP':
            if d[12:16] == b'VP8 ':                         # avec perte
                largeur, hauteur = struct.unpack('<HH', d[26:30])
                return largeur & 0x3FFF, hauteur & 0x3FFF
            if d[12:16] == b'VP8L':                         # sans perte
                bits = struct.unpack('<I', d[21:25])[0]
                return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
            if d[12:16] == b'VP8X':                         # forme étendue
                return int.from_bytes(d[24:27], 'little') + 1, int.from_bytes(d[27:30], 'little') + 1
        if d[:2] == b'\xff\xd8':                            # JPEG : la taille est dans le premier bloc « début d'image »
            i = 2
            while i + 9 <= len(d):
                if d[i] != 0xFF or d[i + 1] == 0xFF:
                    i += 1
                    continue
                marque = d[i + 1]
                if marque == 0x01 or 0xD0 <= marque <= 0xD9:        # marques sans contenu
                    i += 2
                    continue
                if 0xC0 <= marque <= 0xCF and marque not in (0xC4, 0xC8, 0xCC):
                    hauteur, largeur = struct.unpack('>HH', d[i + 5:i + 9])
                    return largeur, hauteur
                i += 2 + struct.unpack('>H', d[i + 2:i + 4])[0]
    except (struct.error, IndexError):
        pass
    return None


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
