"""Logo d'une société, préparé pour l'en-tête et le pied sombres des documents.

Le même travail que dans la page Paramètres, qui le fait dans le navigateur pour tous les formats d'image :
  - les marges vides autour du dessin sont retirées, sinon le logo sort minuscule ;
  - un logo foncé à fond transparent est passé en clair, sinon il ne se lit pas sur l'olive.

Ici, sans bibliothèque d'images et pour les fichiers PNG seulement. Cela sert aux logos importés avant que la page
ne sache les préparer (ils sont repris une fois, au démarrage) et aux envois qui arrivent sans préparation.

pour_courriel() en tire la version de la signature des e-mails : petite, sur fond blanc, en couleurs foncées.
"""
import struct
import zlib
from itertools import accumulate
from operator import mul

SIGNATURE = b'\x89PNG\r\n\x1a\n'
CLAIR = (246, 241, 228)        # blanc cassé des textes de l'en-tête (LOGO_CLAIR dans templates/parametres.html)
OLIVE = (58, 64, 48)           # #3A4030, l'olive des documents : un logo clair prend cette couleur dans les e-mails
SEUIL_CLAIR = 0.75             # clarté moyenne au-dessus de laquelle un logo à fond transparent est dit clair
COURRIEL_MAX = (400, 120)      # taille maximale du logo des e-mails, en pixels : affiché à moitié, il reste net
ALPHA_VISIBLE = 16             # au-dessous, un point compte comme vide
ECART_FOND = 10                # tolérance, par couleur, pour reconnaître un fond uni
SEUIL_FONCE = 0.45             # clarté moyenne (0 à 1) au-dessous de laquelle un logo est dit foncé
POINTS_MAX = 2_000_000         # au-delà, l'image est laissée telle quelle : trop lente à décoder sans bibliothèque
_VISIBLE = bytes(0 if v <= ALPHA_VISIBLE else 1 for v in range(256))


class Illisible(ValueError):
    """Fichier PNG abîmé, trop grand, ou d'une variante que ce module ne lit pas (entrelacé)."""


def _defiltrer(brut, hauteur, octets_ligne, pas):
    """Défait le « filtre » de chaque ligne (chaque octet y est noté par différence avec ses voisins).
    pas : nombre d'octets d'un point, soit la distance au voisin de gauche."""
    lignes, prec, pos = [], bytes(octets_ligne), 0
    for _ in range(hauteur):
        filtre = brut[pos]
        ligne = bytearray(brut[pos + 1:pos + 1 + octets_ligne])
        pos += 1 + octets_ligne
        if filtre == 1:                                   # différence avec le voisin de gauche
            for c in range(pas):
                ligne[c::pas] = bytes(v & 255 for v in accumulate(ligne[c::pas]))
        elif filtre == 2:                                 # différence avec le voisin du dessus
            ligne = bytearray((a + b) & 255 for a, b in zip(ligne, prec))
        elif filtre == 3:                                 # différence avec la moyenne des deux
            for i in range(min(pas, octets_ligne)):
                ligne[i] = (ligne[i] + (prec[i] >> 1)) & 255
            for i in range(pas, octets_ligne):
                ligne[i] = (ligne[i] + ((ligne[i - pas] + prec[i]) >> 1)) & 255
        elif filtre == 4:                                 # différence avec le plus proche de trois voisins (Paeth)
            for i in range(min(pas, octets_ligne)):
                ligne[i] = (ligne[i] + prec[i]) & 255
            for i in range(pas, octets_ligne):
                a, b, c = ligne[i - pas], prec[i], prec[i - pas]
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                ligne[i] = (ligne[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        elif filtre != 0:
            raise Illisible('filtre de ligne inconnu')
        lignes.append(ligne)
        prec = ligne
    return lignes


def lire_png(donnees):
    """(largeur, hauteur, points) d'un fichier PNG : les points en rouge, vert, bleu, opacité, un octet chacun."""
    if donnees[:8] != SIGNATURE:
        raise Illisible("ce n'est pas un fichier PNG")
    pos, entete, palette, transparence, blocs = 8, None, b'', None, []
    while pos + 8 <= len(donnees):
        taille, nom = struct.unpack('>I4s', donnees[pos:pos + 8])
        contenu = donnees[pos + 8:pos + 8 + taille]
        if len(contenu) != taille:
            raise Illisible('fichier tronqué')
        pos += 12 + taille
        if nom == b'IHDR' and taille == 13:
            entete = struct.unpack('>IIBBBBB', contenu)
        elif nom == b'PLTE':
            palette = contenu
        elif nom == b'tRNS':
            transparence = contenu
        elif nom == b'IDAT':
            blocs.append(contenu)
        elif nom == b'IEND':
            break
    if not entete or not blocs:
        raise Illisible('fichier incomplet')
    largeur, hauteur, bits, genre, _, _, entrelace = entete
    canaux = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(genre)
    if canaux is None or bits not in (1, 2, 4, 8, 16) or (bits < 8 and genre not in (0, 3)) or (bits == 16 and genre == 3):
        raise Illisible('format de couleurs inconnu')
    if entrelace:
        raise Illisible('PNG entrelacé')
    if largeur < 1 or hauteur < 1 or largeur * hauteur > POINTS_MAX:
        raise Illisible('image trop grande')
    n = largeur * hauteur
    octets_ligne = (largeur * canaux * bits + 7) // 8
    attendu = hauteur * (octets_ligne + 1)
    try:                                                  # jamais plus que la taille annoncée : pas de « bombe »
        brut = zlib.decompressobj().decompress(b''.join(blocs), attendu)
    except zlib.error as e:
        raise Illisible(f'données illisibles ({e})') from None
    if len(brut) < attendu:
        raise Illisible('données incomplètes')
    brut = b''.join(_defiltrer(brut, hauteur, octets_ligne, max(1, canaux * bits // 8)))

    cle = None                                            # valeur déclarée transparente (gris ou couleur sans opacité)
    if transparence and genre == 0 and len(transparence) >= 2:
        cle = struct.unpack('>H', transparence[:2])[0]
    elif transparence and genre == 2 and len(transparence) >= 6:
        cle = struct.unpack('>HHH', transparence[:6])
    if bits == 16:                                        # on garde l'octet de poids fort de chaque valeur
        brut = brut[0::2]
        cle = cle >> 8 if isinstance(cle, int) else tuple(v >> 8 for v in cle) if cle else None
    elif bits < 8:                                        # valeurs sur 1, 2 ou 4 bits : remises une par octet
        masque, valeurs = (1 << bits) - 1, bytearray()
        for y in range(hauteur):
            ligne = bytearray()
            for octet in brut[y * octets_ligne:(y + 1) * octets_ligne]:
                for d in range(8 - bits, -1, -bits):
                    ligne.append((octet >> d) & masque)
            valeurs += ligne[:largeur]
        brut = bytes(valeurs)

    points = bytearray(b'\xff') * (n * 4)                 # opaque, sauf indication contraire
    if genre == 6:
        points[:] = brut[:n * 4]
    elif genre == 2:
        for c in range(3):
            points[c::4] = brut[c:n * 3:3]
        if cle:
            vide = bytes(cle)
            for i in range(n):
                if brut[3 * i:3 * i + 3] == vide:
                    points[4 * i + 3] = 0
    elif genre == 4:
        for c in range(3):
            points[c::4] = brut[0:n * 2:2]
        points[3::4] = brut[1:n * 2:2]
    elif genre == 0:
        maxi = 255 if bits >= 8 else (1 << bits) - 1
        gris = brut[:n].translate(bytes(min(255, v * 255 // maxi) for v in range(256)))
        for c in range(3):
            points[c::4] = gris
        if cle is not None and cle < 256:
            points[3::4] = brut[:n].translate(bytes(0 if v == cle else 255 for v in range(256)))
    else:                                                 # palette : chaque valeur renvoie à une couleur
        if not palette:
            raise Illisible('palette absente')
        for c in range(3):
            points[c::4] = brut[:n].translate(palette[c::3].ljust(256, b'\x00')[:256])
        if transparence:
            points[3::4] = brut[:n].translate(transparence.ljust(256, b'\xff')[:256])
    return largeur, hauteur, points


def ecrire_png(largeur, hauteur, points):
    """Fichier PNG (rouge, vert, bleu, opacité sur 8 bits) à partir des points."""
    def bloc(nom, contenu):
        return struct.pack('>I', len(contenu)) + nom + contenu + struct.pack('>I', zlib.crc32(nom + contenu) & 0xFFFFFFFF)
    pas = largeur * 4
    lignes = b''.join(b'\x00' + bytes(points[y * pas:(y + 1) * pas]) for y in range(hauteur))
    return (SIGNATURE + bloc(b'IHDR', struct.pack('>IIBBBBB', largeur, hauteur, 8, 6, 0, 0, 0))
            + bloc(b'IDAT', zlib.compress(lignes, 9)) + bloc(b'IEND', b''))


def _analyser(largeur, hauteur, points):
    """Ce que montre l'image : (transparent, cadre, clarte).

    transparent : fond transparent (sinon plein) ; cadre : (x0, y0, x1, y1), le rectangle du dessin, sans les marges
    vides ; clarte : clarté moyenne du dessin, de 0 (noir) à 1 (blanc), ou None sur fond plein, où elle n'a pas de sens.
    """
    n = largeur * hauteur
    opacites = bytes(points[3::4])
    transparent = min(opacites) < 250
    if transparent:
        visibles = opacites.translate(_VISIBLE)           # 1 : point du dessin ; 0 : vide
    else:
        # Fond uni quand les quatre coins ont la même couleur : le dessin est tout ce qui s'en écarte
        coins = [bytes(points[i:i + 3]) for i in (0, (largeur - 1) * 4, (hauteur - 1) * largeur * 4, (n - 1) * 4)]
        if all(abs(a - b) <= ECART_FOND for coin in coins for a, b in zip(coin, coins[0])):
            masque = 0
            for c in range(3):
                table = bytes(0 if abs(v - coins[0][c]) <= ECART_FOND else 1 for v in range(256))
                masque |= int.from_bytes(bytes(points[c::4]).translate(table), 'big')
            visibles = masque.to_bytes(n, 'big')
        else:
            visibles = b'\x01' * n

    x0, y0, x1, y1 = largeur, hauteur, -1, -1             # cadre du dessin
    for y in range(hauteur):
        ligne = visibles[y * largeur:(y + 1) * largeur]
        gauche = ligne.find(b'\x01')
        if gauche < 0:
            continue
        y0, y1 = min(y0, y), y
        x0, x1 = min(x0, gauche), max(x1, ligne.rfind(b'\x01'))
    if x1 < 0:                                            # image unie : gardée entière
        x0, y0, x1, y1 = 0, 0, largeur - 1, hauteur - 1

    clarte = None
    if transparent:                                       # clarté moyenne du dessin, sur un échantillon de points
        somme = poids = 0.0
        for i in range(0, n, max(1, n // 40000)):
            a = opacites[i]
            if a > ALPHA_VISIBLE:
                somme += (0.2126 * points[4 * i] + 0.7152 * points[4 * i + 1] + 0.0722 * points[4 * i + 2]) * a
                poids += 255.0 * a
        clarte = somme / poids if poids > 0 else None
    return transparent, (x0, y0, x1, y1), clarte


def _recadrer(largeur, points, cadre):
    """Les points du rectangle cadre = (x0, y0, x1, y1), ligne après ligne."""
    x0, y0, x1, y1 = cadre
    return bytearray(b''.join(points[(y * largeur + x0) * 4:(y * largeur + x1 + 1) * 4] for y in range(y0, y1 + 1)))


def preparer(donnees, clair=None):
    """Recadre un logo PNG au plus près de son dessin et, s'il est foncé sur fond transparent, le passe en clair.

    clair : True ou False pour l'imposer ; None pour décider d'après le logo (foncé → passé en clair).
    Renvoie le constat — largeur, hauteur, origine, transparent, fonce, clair — et « png » : les octets du fichier
    préparé, ou None quand le fichier d'origine convient déjà. Lève Illisible si le fichier ne peut pas être lu.
    """
    largeur, hauteur, points = lire_png(donnees)
    transparent, cadre, clarte = _analyser(largeur, hauteur, points)
    fonce = clarte is not None and clarte < SEUIL_FONCE
    clair = bool(transparent and (fonce if clair is None else clair))
    if clair:                                             # le même dessin, d'une seule couleur claire
        for c in range(3):
            points[c::4] = bytes([CLAIR[c]]) * (largeur * hauteur)

    x0, y0, x1, y1 = cadre
    lw, lh = x1 - x0 + 1, y1 - y0 + 1
    png = None
    if clair or (lw, lh) != (largeur, hauteur):
        if (lw, lh) != (largeur, hauteur):
            points = _recadrer(largeur, points, cadre)
        png = ecrire_png(lw, lh, points)
    return {'largeur': lw, 'hauteur': lh, 'origine': (largeur, hauteur), 'transparent': transparent,
            'fonce': fonce, 'clair': clair, 'png': png}


def pour_courriel(donnees, maxi=COURRIEL_MAX):
    """Logo de la signature des e-mails, qui s'affichent sur fond blanc. Renvoie (octets du PNG, largeur, hauteur).

    - recadré au plus près du dessin, comme pour les documents ;
    - un logo clair à fond transparent (celui passé en clair pour l'en-tête olive, ou un logo blanc) est repassé
      en olive : sur du blanc, il ne se verrait pas ;
    - réduit pour tenir dans maxi (chaque point de l'image réduite est la moyenne de ceux qu'il couvre) ;
    - posé sur du blanc : il reste lisible dans les messageries en mode sombre.
    Lève Illisible si le fichier ne peut pas être lu.
    """
    largeur, hauteur, points = lire_png(donnees)
    transparent, cadre, clarte = _analyser(largeur, hauteur, points)
    x0, y0, x1, y1 = cadre
    if (x1 - x0 + 1, y1 - y0 + 1) != (largeur, hauteur):
        points, largeur, hauteur = _recadrer(largeur, points, cadre), x1 - x0 + 1, y1 - y0 + 1
    if transparent and clarte is not None and clarte >= SEUIL_CLAIR:
        for c in range(3):
            points[c::4] = bytes([OLIVE[c]]) * (largeur * hauteur)

    k = max(1, -(-largeur // maxi[0]), -(-hauteur // maxi[1]))   # réduction d'un facteur entier, arrondi au-dessus
    nl, nh = -(-largeur // k), -(-hauteur // k)
    plein = k * k * 255              # opacité d'un carré de k × k points entièrement couvert
    sortie = bytearray(nl * nh * 4)
    pas = largeur * 4
    for oy in range(nh):
        sa, sr, sv, sb = [0] * nl, [0] * nl, [0] * nl, [0] * nl
        for y in range(oy * k, min(hauteur, oy * k + k)):
            ligne = points[y * pas:(y + 1) * pas]
            rouge, vert, bleu, opacite = ligne[0::4], ligne[1::4], ligne[2::4], ligne[3::4]
            for ox in range(nl):
                d, f = ox * k, ox * k + k
                a = opacite[d:f]
                sa[ox] += sum(a)
                sr[ox] += sum(map(mul, rouge[d:f], a))
                sv[ox] += sum(map(mul, vert[d:f], a))
                sb[ox] += sum(map(mul, bleu[d:f], a))
        for ox in range(nl):
            fond = (plein - sa[ox]) * 255 + plein // 2         # ce que le dessin ne couvre pas est blanc (+ arrondi)
            i = (oy * nl + ox) * 4
            sortie[i:i + 4] = bytes(((sr[ox] + fond) // plein, (sv[ox] + fond) // plein, (sb[ox] + fond) // plein, 255))
    return ecrire_png(nl, nh, sortie), nl, nh
