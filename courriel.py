"""Envoi d'e-mails par SMTP et modèles de messages (aucune dépendance à l'application)."""
import base64
import html
import re
import smtplib
import socket
import ssl
from collections import Counter, namedtuple
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from html.parser import HTMLParser


class CourrielErreur(RuntimeError):
    """L'envoi a échoué ; le message est destiné à l'utilisateur."""


SECURITES = {'starttls': 'STARTTLS (port 587)', 'ssl': 'SSL/TLS (port 465)', 'aucune': 'Aucune (déconseillé)'}

OBJET_DEFAUT = '{type} n° {numero} — {societe}'
MESSAGE_DEFAUT = (
    "Bonjour,\n\n"
    "Veuillez trouver ci-joint notre {type_min} n° {numero} du {date}, d'un montant de {montant}.\n\n"
    "Nous restons à votre disposition pour toute information.\n\n"
    "Cordialement,\n{societe}")
RELANCE_OBJET_DEFAUT = 'Rappel : facture n° {numero} en attente de règlement'
RELANCE_MESSAGE_DEFAUT = (
    "Bonjour,\n\n"
    "Sauf erreur de notre part, la facture n° {numero} du {date}, arrivée à échéance le {echeance}, "
    "reste à régler pour un montant de {reste}.\n\n"
    "Nous vous remercions de bien vouloir procéder à son règlement. "
    "Si celui-ci a déjà été effectué, merci de ne pas tenir compte de ce message.\n\n"
    "Cordialement,\n{societe}")
VARIABLES = ('type', 'type_min', 'numero', 'date', 'echeance', 'montant', 'reste', 'client', 'societe',
             'jours_retard')

_RE_ADRESSE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)+")


def adresses(texte, maxi=5):
    """« a@x.tn, b@y.tn » → ['a@x.tn', 'b@y.tn']. ValueError si une adresse est invalide."""
    out = []
    for a in re.split(r'[,;\s]+', (texte or '').strip()):
        if not a:
            continue
        if len(a) > 254 or not _RE_ADRESSE.fullmatch(a):
            raise ValueError(f'Adresse e-mail invalide : « {a[:60]} ».')
        if a.lower() not in [x.lower() for x in out]:
            out.append(a)
    if len(out) > maxi:
        raise ValueError(f'{maxi} destinataires au maximum.')
    return out


def remplir(modele, variables):
    """Remplace {numero}, {montant}… Une variable inconnue est laissée telle quelle."""
    return re.sub(r'\{(\w+)\}', lambda m: str(variables.get(m.group(1), m.group(0))), modele or '')


def _une_ligne(texte, maxi=200):
    return re.sub(r'[\r\n\x00-\x1f]+', ' ', texte or '').strip()[:maxi]


def _reponse(e):
    """Réponse du serveur jointe à une erreur SMTP : « 535 5.7.8 Error: authentication failed »."""
    texte = e.smtp_error.decode('utf-8', 'replace') if isinstance(e.smtp_error, bytes) else str(e.smtp_error)
    return _une_ligne(f'{e.smtp_code} {texte}', 110)


def _expliquer(e, cfg):
    hote = f"{cfg.get('host')}:{cfg.get('port')}"
    if isinstance(e, smtplib.SMTPAuthenticationError):
        # La connexion et le chiffrement ont réussi : c'est le couple identifiant / mot de passe que le serveur refuse.
        # Sa réponse exacte est citée (elle dit parfois pourquoi) ; viennent ensuite les causes les plus fréquentes.
        mdp = cfg.get('password') or ''
        if not mdp:
            conseil = "aucun mot de passe n'est enregistré : saisissez celui de la boîte mail"
        elif mdp != mdp.strip():
            conseil = 'le mot de passe enregistré commence ou finit par une espace : ressaisissez-le'
        else:
            conseil = ("vérifiez le mot de passe (celui de la boîte mail, pas celui de Facturna) et l'identifiant "
                       "(adresse complète, ou partie avant @, selon le serveur)")
        return f"Identifiant ou mot de passe refusé par le serveur d'envoi (« {_reponse(e)} ») : {conseil}."
    if isinstance(e, UnicodeError):
        return "Caractère non pris en charge dans l'identifiant ou une adresse : n'utilisez que des lettres non accentuées."
    if isinstance(e, smtplib.SMTPRecipientsRefused):
        return 'Adresse du destinataire refusée par le serveur.'
    if isinstance(e, smtplib.SMTPSenderRefused):
        return "Adresse de l'expéditeur refusée par le serveur."
    if isinstance(e, smtplib.SMTPNotSupportedError):
        return "Le serveur ne propose pas le chiffrement ou l'authentification demandés."
    if isinstance(e, ssl.SSLError):
        return f'Connexion chiffrée impossible avec {hote} (vérifiez le port et le mode de sécurité).'
    if isinstance(e, (socket.timeout, TimeoutError)):
        return f"Le serveur {hote} ne répond pas (délai dépassé)."
    if isinstance(e, (ConnectionError, socket.gaierror, OSError)) and not isinstance(e, smtplib.SMTPException):
        return f'Connexion impossible à {hote} (adresse, port ou pare-feu).'
    return f"Le serveur d'envoi a refusé le message : {_une_ligne(str(e), 160)}"


def _en_html(texte):
    return html.escape(texte).replace('\n', '<br>\n')


# ─── SIGNATURE MISE EN FORME ──────────────────────────────────────────────────
# La signature se tape, ou se colle telle quelle depuis Outlook, Word ou une messagerie web. Rien de ce qui arrive
# n'est gardé tel quel : le texte est relu (lire_signature) et seuls le gras, l'italique, le souligné, la couleur,
# la police, la taille et les liens en sont retenus, puis réécrits ici (signature_html), tout texte échappé.
# Images, tableaux, scripts et styles disparaissent.
# Une signature est une liste de lignes ; une ligne, une liste de morceaux (texte, Style).
Style = namedtuple('Style', 'gras italique souligne couleur police taille lien', defaults=(False, False, False, '', '', '', ''))
SIMPLE = Style()
POSITIONS = ('gauche', 'dessous')                              # place du logo de la société par rapport à la signature
LOGO_AFFICHE = {'gauche': (170, 60), 'dessous': (200, 60)}     # taille maximale du logo affiché, en pixels
SIGNATURE_LIGNES, SIGNATURE_LONGUEUR = 20, 1000                # au-delà, la signature est coupée
SOURCE_MAXI = 300_000              # taille maximale du texte mis en forme relu (un collage venu de Word est bavard)
PROFONDEUR_MAXI = 150              # éléments emboîtés suivis ; plus profond, la mise en forme n'est plus lue
COULEUR_SIGNATURE = '#3a4030'      # l'olive des documents : couleur de la signature quand rien d'autre n'est demandé
POLICE_MESSAGE, TAILLE_MESSAGE = 'Arial,Helvetica,sans-serif', 14      # police et taille (en pixels) des messages

_BLOCS = frozenset('address article aside blockquote caption center dd details dialog dir div dl dt fieldset figcaption figure '
                   'footer form h1 h2 h3 h4 h5 h6 header hr li main menu nav ol p pre section summary table tbody tfoot thead '
                   'tr ul'.split())                            # éléments qui commencent et finissent une ligne
_SAUTES = frozenset('head script style title template noscript svg math object iframe select textarea button xml map audio '
                    'video canvas'.split())                    # éléments dont le contenu n'est pas du texte à garder
_VIDES = frozenset('area base br col embed hr img input link meta param source track wbr'.split())     # jamais refermés
_IMAGES = frozenset('img picture svg canvas object embed v:imagedata v:shape'.split())
_GRAS = frozenset('b strong h1 h2 h3 h4 h5 h6 th'.split())
_ITALIQUE = frozenset('i em cite var dfn'.split())
_SOULIGNE = frozenset('u ins'.split())
_TAILLES_FONT = {'1': '10px', '2': '13px', '3': '16px', '4': '18px', '5': '24px', '6': '32px', '7': '48px'}   # <font size="…">
_RE_BLANCS = re.compile(r'[ \t\r\n\f\v]+')                     # l'espace insécable n'en fait pas partie : elle est gardée
# Caractères sans dessin (de contrôle, de largeur nulle, de sens d'écriture, marque d'ordre des octets) : retirés du texte
_RE_INVISIBLES = re.compile('[\x00-\x1f\x7f' + ''.join(f'{chr(a)}-{chr(b)}' for a, b in (
    (0x200B, 0x200F), (0x2028, 0x202E), (0x2060, 0x2064), (0xFEFF, 0xFEFF))) + ']')
_RE_LIEN_ECRIT = re.compile(r"(?P<adresse>[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+)"
                            r"|(?P<site>(?<![A-Za-z0-9@./])(?:https?://|www\.)[^\s<>\"'()]+)", re.I)
# Polices : celle demandée, suivie de polices proches présentes sur tous les appareils
_SUITES = {'serif': ('Georgia', 'Times New Roman', 'serif'), 'sans-serif': ('Arial', 'Helvetica', 'sans-serif'),
           'monospace': ('Courier New', 'Courier', 'monospace'), 'cursive': ('cursive',)}
_GENERIQUES = {'serif': 'serif', 'ui-serif': 'serif', 'sans-serif': 'sans-serif', 'ui-sans-serif': 'sans-serif',
               'system-ui': 'sans-serif', 'monospace': 'monospace', 'ui-monospace': 'monospace', 'cursive': 'cursive',
               'fantasy': 'cursive'}
_POLICES_IGNOREES = frozenset(('blinkmacsystemfont', 'apple color emoji', 'segoe ui emoji', 'segoe ui symbol',
                               'noto color emoji', 'inherit', 'initial', 'unset', 'revert'))
_RE_NOM_POLICE = re.compile(r'[A-Za-z][A-Za-z0-9 \-]{0,39}')
_RE_SERIF = re.compile(r'times|georgia|garamond|cambria|palatino|antiqua|baskerville|bodoni|century|constantia|didot|goudy'
                       r'|perpetua|rockwell|bookman|calisto|caslon|minion|sitka|roman|(?<!sans[ -])serif|merriweather|playfair')
_RE_MONO = re.compile(r'courier|consolas|mono|menlo|lucida console')
_RE_CURSIVE = re.compile(r'script|handwriting|corsiva|brush|calligraph')
_COULEURS = {'black': (0, 0, 0), 'navy': (0, 0, 128), 'darkblue': (0, 0, 139), 'mediumblue': (0, 0, 205), 'blue': (0, 0, 255),
             'darkgreen': (0, 100, 0), 'green': (0, 128, 0), 'teal': (0, 128, 128), 'midnightblue': (25, 25, 112),
             'dimgray': (105, 105, 105), 'dimgrey': (105, 105, 105), 'maroon': (128, 0, 0), 'purple': (128, 0, 128),
             'olive': (128, 128, 0), 'gray': (128, 128, 128), 'grey': (128, 128, 128), 'darkred': (139, 0, 0),
             'brown': (165, 42, 42), 'darkgray': (169, 169, 169), 'darkgrey': (169, 169, 169), 'silver': (192, 192, 192),
             'red': (255, 0, 0), 'orange': (255, 165, 0), 'white': (255, 255, 255)}


def _couleur(valeur):
    """« #1F3864 », « rgb(31, 56, 100) », « navy » → « #1f3864 ». None si la valeur ne dit rien ; '' pour la couleur
    habituelle, qui remplace aussi une couleur trop claire pour se lire sur le fond blanc d'un e-mail."""
    v = valeur.strip().lower()
    m = re.fullmatch(r'#([0-9a-f]{3}|[0-9a-f]{6})', v)
    if m:
        h = m.group(1) if len(m.group(1)) == 6 else ''.join(c * 2 for c in m.group(1))
        rvb = tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    else:
        m = re.fullmatch(r'rgba?\(\s*(\d{1,3})[\s,]+(\d{1,3})[\s,]+(\d{1,3})\s*(?:[,/]\s*(\d*\.?\d+)(%?)\s*)?\)', v)
        if m:
            if m.group(4) and float(m.group(4)) / (100 if m.group(5) else 1) < 0.5:
                return None                                   # couleur presque transparente : ignorée
            rvb = tuple(min(255, int(m.group(i))) for i in (1, 2, 3))
        elif v in _COULEURS:
            rvb = _COULEURS[v]
        else:
            return None
    if 0.2126 * rvb[0] + 0.7152 * rvb[1] + 0.0722 * rvb[2] > 200:
        return ''
    couleur = '#%02x%02x%02x' % rvb
    return '' if couleur == COULEUR_SIGNATURE else couleur


def _police(valeur):
    """« "Garamond",serif » → « Garamond,Georgia,'Times New Roman',serif » : la police demandée, puis des polices proches
    présentes partout (celle demandée manque sur bien des téléphones). None si la valeur ne dit rien ; '' pour la
    police habituelle des messages."""
    principale, famille = '', ''
    for brut in valeur.split(','):
        nom = ' '.join(brut.replace('"', ' ').replace("'", ' ').split())
        if nom.lower() in _GENERIQUES:
            famille = famille or _GENERIQUES[nom.lower()]
        elif not principale and nom.lower() not in _POLICES_IGNOREES and _RE_NOM_POLICE.fullmatch(nom):
            principale = nom
    if not principale and not famille:
        return None
    if not famille:
        bas = principale.lower()
        famille = ('serif' if _RE_SERIF.search(bas) else 'monospace' if _RE_MONO.search(bas)
                   else 'cursive' if _RE_CURSIVE.search(bas) else 'sans-serif')
    noms = ([principale] if principale else []) + [n for n in _SUITES[famille] if n.lower() != principale.lower()]
    police = ','.join(f"'{n}'" if ' ' in n else n for n in noms)
    return '' if police == POLICE_MESSAGE else police


def _taille(valeur):
    """« 10.0pt », « 13px » → « 13px » (entre 9 et 28). None si la valeur ne dit rien ; '' pour la taille des messages."""
    m = re.fullmatch(r'(\d{1,3}(?:\.\d+)?)\s*(pt|px)', valeur.strip().lower())
    if not m:
        return None
    px = min(28, max(9, int(float(m.group(1)) * (4 / 3 if m.group(2) == 'pt' else 1) + 0.5)))
    return '' if px == TAILLE_MESSAGE else f'{px}px'


def _lien(valeur):
    """Adresse d'un lien, gardée seulement si elle mène à un site, à une adresse e-mail ou à un numéro de téléphone."""
    v = (valeur or '').strip()
    if len(v) > 300 or re.search(r'[\s<>"\'\\\x00-\x1f\x7f]', v):
        return ''
    bas = v.lower()
    if re.fullmatch(r'https?://[^/?#@]+\.[^/?#@]+([/?#].*)?', bas):
        return v
    if bas.startswith('mailto:') and _RE_ADRESSE.fullmatch(v[7:].partition('?')[0]):
        return v
    if re.fullmatch(r'tel:\+?[0-9().\-]{3,30}', bas):
        return v
    return ''


def _lien_ecrit(texte):
    """Lien que désigne un texte qui est, à lui seul, une adresse e-mail ou l'adresse d'un site ; '' sinon."""
    m = _RE_LIEN_ECRIT.fullmatch(texte)
    if not m:
        return ''
    return _lien('mailto:' + texte if m.group('adresse') else texte if '://' in texte else 'http://' + texte)


def _style_css(style, css):
    """Le style, après les déclarations CSS d'un élément ; None si elles le masquent : son contenu est alors sauté."""
    for declaration in css.split(';'):
        nom, _, valeur = declaration.partition(':')
        nom, valeur = nom.strip().lower(), valeur.replace('!important', '').strip()
        bas = valeur.lower()
        if nom == 'font-weight':
            if bas in ('bold', 'bolder') or (bas.isdigit() and int(bas) >= 600):
                style = style._replace(gras=True)
            elif bas in ('normal', 'lighter') or bas.isdigit():
                style = style._replace(gras=False)
        elif nom == 'font-style':
            if bas.startswith(('italic', 'oblique')):
                style = style._replace(italique=True)
            elif bas == 'normal':
                style = style._replace(italique=False)
        elif nom in ('text-decoration', 'text-decoration-line'):
            if 'underline' in bas:
                style = style._replace(souligne=True)
        elif nom == 'color':
            couleur = _couleur(valeur)
            style = style if couleur is None else style._replace(couleur=couleur)
        elif nom == 'font-family':
            police = _police(valeur)
            style = style if police is None else style._replace(police=police)
        elif nom == 'font-size':
            taille = _taille(valeur)
            style = style if taille is None else style._replace(taille=taille)
        elif (nom, bas) in (('display', 'none'), ('visibility', 'hidden'), ('visibility', 'collapse'), ('mso-hide', 'all')):
            return None
    return style


class _Lecteur(HTMLParser):
    """Relit un texte mis en forme : n'en retient que les lignes, et la mise en forme de chaque morceau de texte."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lignes, self.ligne = [], []
        self.pile = []                   # éléments ouverts : (balise, style à reprendre à sa fermeture, contenu sauté ?)
        self.ouverts = Counter()         # nombre d'éléments ouverts par balise
        self.style = SIMPLE
        self.saute = 0                   # éléments ouverts dont le contenu est sauté
        self.attente = None              # style de l'espace qui attend le prochain mot de la ligne (None : aucune)
        self.images = False              # la source contenait des images : elles ne sont pas reprises

    def fin_ligne(self, vide_aussi=False):
        if self.ligne or vide_aussi:
            self.lignes.append(self.ligne)
            self.ligne = []
        self.attente = None

    def ajouter(self, texte, style):
        if self.ligne and self.ligne[-1][1] == style:
            self.ligne[-1] = (self.ligne[-1][0] + texte, style)
        else:
            self.ligne.append((texte, style))

    def handle_starttag(self, tag, attrs):
        style, saute = self.style, bool(self.saute)
        if not saute:
            if tag in _IMAGES:
                self.images = True
            if tag == 'br':
                self.fin_ligne(vide_aussi=True)
            elif tag in _BLOCS:
                self.fin_ligne()
            elif tag in ('td', 'th') and self.ligne:
                self.attente = self.style              # deux cellules d'une même rangée : séparées par une espace
        if tag in _VIDES or len(self.pile) >= PROFONDEUR_MAXI:
            return
        if not saute:
            a = {}
            for nom, valeur in attrs:                  # attribut répété : le premier compte, comme dans un navigateur
                a.setdefault(nom, valeur or '')
            if tag in _GRAS:
                style = style._replace(gras=True)
            elif tag in _ITALIQUE:
                style = style._replace(italique=True)
            elif tag in _SOULIGNE:
                style = style._replace(souligne=True)
            elif tag == 'a':
                style = style._replace(lien=_lien(a.get('href')))
            elif tag == 'font':                        # ancienne écriture, encore employée par Gmail et LibreOffice
                couleur, police = _couleur(a.get('color', '')), _police(a.get('face', ''))
                taille = _taille(_TAILLES_FONT.get(a.get('size', '').strip(), ''))
                style = style._replace(couleur=style.couleur if couleur is None else couleur,
                                       police=style.police if police is None else police,
                                       taille=style.taille if taille is None else taille)
            style = _style_css(style, a['style']) if a.get('style') else style
        # Élément ouvert : son style vaut jusqu'à sa fermeture ; contenu sauté (script, style, élément masqué…) noté
        nouveau = not saute and (tag in _SAUTES or style is None)
        self.pile.append((tag, self.style, nouveau))
        self.ouverts[tag] += 1
        self.saute += nouveau
        if not saute and style is not None:
            self.style = style

    def handle_endtag(self, tag):
        if not self.ouverts[tag]:
            return                                     # fermeture sans ouverture : ignorée
        while self.pile:
            nom, style, saute = self.pile.pop()
            self.ouverts[nom] -= 1
            self.style = style
            self.saute -= saute
            if nom == tag:
                break
        if not self.saute and tag in _BLOCS:
            self.fin_ligne()

    def handle_data(self, data):
        if self.saute:
            return
        texte = _RE_BLANCS.sub(' ', data)
        if texte.startswith(' '):
            self.attente = self.style
            texte = texte[1:]
        if not texte:
            return
        suite = texte.endswith(' ')
        if self.attente is not None and self.ligne:
            self.ajouter(' ', self.attente)
        self.ajouter(texte[:-1] if suite else texte, self.style)
        self.attente = self.style if suite else None


def _ranger(lignes):
    """Met une signature au propre : caractères invisibles et lignes vides du début et de la fin retirés, jamais deux
    lignes vides de suite, un lien dont le texte est l'adresse même laissé à signature_html, taille bornée."""
    propres, reste = [], SIGNATURE_LONGUEUR
    for ligne in lignes:
        morceaux = []
        for texte, style in ligne:
            texte = _RE_INVISIBLES.sub('', texte)[:reste]
            if not texte:
                continue
            reste -= len(texte)
            if morceaux and morceaux[-1][1] == style:
                morceaux[-1] = (morceaux[-1][0] + texte, style)
            else:
                morceaux.append((texte, style))
        while morceaux and not morceaux[0][0].strip(' '):       # espaces en début et en fin de ligne
            morceaux.pop(0)
        while morceaux and not morceaux[-1][0].strip(' '):
            morceaux.pop()
        if morceaux:
            morceaux[0] = (morceaux[0][0].lstrip(' '), morceaux[0][1])
            morceaux[-1] = (morceaux[-1][0].rstrip(' '), morceaux[-1][1])
        if not ''.join(texte for texte, _ in morceaux).replace('\xa0', ' ').strip():
            morceaux = []                                       # ligne sans rien de visible : ligne vide
        # Lien dont le texte est l'adresse elle-même : le lien se déduit du texte (il le suivra s'il est corrigé)
        i = 0
        while i < len(morceaux):
            j = i
            while j < len(morceaux) and morceaux[j][1].lien == morceaux[i][1].lien:
                j += 1
            ecrit = ''.join(texte for texte, _ in morceaux[i:j])
            if morceaux[i][1].lien and (_lien_ecrit(ecrit.strip()) or not ecrit.strip()):
                morceaux[i:j] = [(texte, style._replace(lien='')) for texte, style in morceaux[i:j]]
            i = j
        fusion = []
        for texte, style in morceaux:
            if fusion and fusion[-1][1] == style:
                fusion[-1] = (fusion[-1][0] + texte, style)
            else:
                fusion.append((texte, style))
        if fusion or (propres and propres[-1]):
            propres.append(fusion)
    propres = propres[:SIGNATURE_LIGNES]
    while propres and not propres[-1]:
        propres.pop()
    return propres


def lire_signature(source):
    """Signature tapée ou collée avec sa mise en forme → (lignes, images). images : la source contenait des images,
    qui ne sont pas reprises (le logo vient des paramètres de la société)."""
    lecteur = _Lecteur()
    try:
        lecteur.feed((source or '')[:SOURCE_MAXI])
        lecteur.close()
    except Exception:              # source trop abîmée pour être lue jusqu'au bout : ce qui a été lu est gardé
        pass
    lecteur.fin_ligne()
    return _ranger(lecteur.lignes), lecteur.images


def lignes_texte(texte):
    """Signature en texte simple → lignes sans mise en forme."""
    return _ranger([[(re.sub(r'[\t\f\v]', ' ', ligne), SIMPLE)] for ligne in re.split(r'\r\n|\r|\n', texte or '')])


def signature_enregistree(riche, texte):
    """Lignes de la signature telle qu'elle est enregistrée : sa version mise en forme si elle en a une, sinon son
    texte. La version mise en forme est relue à chaque fois : rien de ce qui est en base ne part tel quel."""
    return lire_signature(riche)[0] if riche else lignes_texte(texte)


def mise_en_forme(lignes):
    """Vrai si la signature porte une mise en forme : elle ne se résume pas à son texte."""
    return any(style != SIMPLE for ligne in lignes for _, style in ligne)


def remplir_signature(lignes, variables):
    """La signature, {societe} remplacé (comme remplir)."""
    return [[(remplir(texte, variables), style) for texte, style in ligne] for ligne in lignes]


def signature_texte(lignes):
    """La signature en texte seul, pour les messageries sans HTML ; l'adresse d'un lien suit son texte, entre parenthèses."""
    sortie = []
    for ligne in lignes:
        texte, i = '', 0
        while i < len(ligne):
            lien, j = ligne[i][1].lien, i
            while j < len(ligne) and ligne[j][1].lien == lien:
                texte += ligne[j][0]
                j += 1
            if lien:
                texte += f" ({lien[7:] if lien.lower().startswith('mailto:') else lien})"
            i = j
        sortie.append(texte)
    return '\n'.join(sortie)


def _avec_liens(ligne):
    """Les adresses e-mail et les adresses de sites écrites dans le texte deviennent des liens."""
    sortie = []
    for texte, style in ligne:
        debut = 0
        for m in () if style.lien else _RE_LIEN_ECRIT.finditer(texte):
            ecrit = m.group(0) if m.group('adresse') else m.group(0).rstrip('.,;:!?')
            lien = _lien_ecrit(ecrit)
            if lien:
                if m.start() > debut:
                    sortie.append((texte[debut:m.start()], style))
                sortie.append((ecrit, style._replace(lien=lien)))
                debut = m.start() + len(ecrit)
        if debut < len(texte):
            sortie.append((texte[debut:], style))
    return sortie


def _morceau_html(texte, style):
    h = html.escape(texte)
    if style.souligne:
        h = f'<u>{h}</u>'
    if style.italique:
        h = f'<i>{h}</i>'
    if style.gras:
        h = f'<b>{h}</b>'
    css = ';'.join(f'{nom}:{valeur}' for nom, valeur in (('color', style.couleur), ('font-family', style.police),
                                                       ('font-size', style.taille)) if valeur)
    if css:
        h = f'<span style="{css}">{h}</span>'
    if style.lien:
        h = f'<a href="{html.escape(style.lien)}">{h}</a>'
    return h


def signature_html(lignes, liens=False):
    """La signature en HTML, écrite ici de bout en bout : le texte est échappé, et les seules balises sont b, i, u,
    span (couleur, police, taille), a et br. liens : les adresses écrites dans le texte deviennent des liens (pour
    l'envoi et l'aperçu ; pas dans la zone de saisie, où le lien suivrait mal le texte qu'on corrige)."""
    return '<br>'.join(''.join(_morceau_html(texte, style) for texte, style in (_avec_liens(ligne) if liens else ligne))
                       for ligne in lignes)


def bloc_signature(lignes, logo=None, position='gauche', nom=''):
    """Fin d'un e-mail en HTML : la signature et le logo de la société — à gauche du texte, ou dessous.

    lignes : la signature (lire_signature, lignes_texte). logo : (adresse de l'image, largeur et hauteur du fichier)
    ou None ; l'adresse est « cid:… » dans un e-mail, celle du site dans l'aperçu de la page Paramètres. Le logo est
    affiché deux fois plus petit que son fichier au plus, pour rester net sur les écrans fins. nom : texte montré à
    sa place quand les images sont bloquées. Le logo se place à gauche dans un tableau, et l'écart qui l'en sépare
    est la marge d'une case : ce sont les seuls moyens qui tiennent dans toutes les messageries (Outlook ignore les
    marges d'un tableau). Tout est échappé ici : le résultat se pose tel quel dans une page.
    """
    texte, image = signature_html(lignes, liens=True), ''
    if logo:
        adresse, largeur, hauteur = logo
        maxi = LOGO_AFFICHE.get(position, LOGO_AFFICHE['dessous'])
        echelle = min(1, maxi[0] / largeur, maxi[1] / hauteur)
        l, h = max(1, round(largeur * echelle)), max(1, round(hauteur * echelle))
        image = (f'<img src="{html.escape(adresse)}" width="{l}" height="{h}" alt="{html.escape(nom)}" '
                 f'style="display:block;border:0;width:{l}px;height:{h}px">')
    # Taille du texte : quand toute la signature donne la sienne (signature collée), la plus petite sert de base — chaque
    # ligne garde ainsi l'interligne de son propre texte, comme dans la messagerie d'origine ; sinon, celle des messages
    tailles = [int(style.taille[:-2]) if style.taille else 0 for ligne in lignes for _, style in ligne]
    ecriture = f'font-size:{min(tailles) if tailles and all(tailles) else TAILLE_MESSAGE}px;line-height:1.4;color:#3A4030'
    if image and texte and position == 'gauche':
        return ('<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse"><tr>'
                f'<td valign="middle" style="padding:0 14px 0 0;vertical-align:middle">{image}</td>'
                f'<td valign="middle" style="padding:0;vertical-align:middle;font-family:{POLICE_MESSAGE};{ecriture}">'
                f'{texte}</td></tr></table>')
    return ((f'<div style="{ecriture}">{texte}</div>' if texte else '')
            + (f'<div style="margin-top:12px">{image}</div>' if image else ''))


def page_html(texte, fin=''):
    """Version HTML du message : le même texte, une ligne vide, puis la fin du message (bloc_signature). La ligne
    vide est faite de deux retours à la ligne : une marge ne serait pas respectée par toutes les messageries."""
    return ('<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"></head>'
            '<body style="margin:0;padding:0;background:#ffffff">'
            f'<div style="font-family:{POLICE_MESSAGE};font-size:{TAILLE_MESSAGE}px;line-height:1.5;color:#222222">'
            f'{_en_html(texte)}{"<br><br>" if fin else ""}{fin}</div></body></html>')


def envoyer(cfg, destinataires, objet, texte, pieces=(), cci=(), signature=None):
    """Envoie un message texte avec pièces jointes [(nom, octets, type MIME)].

    cfg : host, port, securite ('starttls' | 'ssl' | 'aucune'), user, password,
          expediteur (adresse), nom (nom affiché), repondre_a (facultatif).
    signature : ajoutée à la fin du message — {'lignes': la signature (lire_signature ; ou 'texte' : son texte simple),
          'logo': (octets PNG, largeur, hauteur) ou None, 'position': 'gauche' (logo à gauche du texte) ou 'dessous'}.
          Avec un logo ou une mise en forme, le message a aussi une version HTML ; le texte seul reste lisible partout.
    """
    if not cfg.get('host') or not cfg.get('expediteur'):
        raise CourrielErreur("L'envoi d'e-mails n'est pas configuré (Paramètres → E-mail).")
    if not destinataires:
        raise CourrielErreur('Aucun destinataire.')
    domaine = cfg['expediteur'].rsplit('@', 1)[-1]
    msg = EmailMessage()
    msg['From'] = formataddr((_une_ligne(cfg.get('nom', ''), 80), cfg['expediteur']))
    msg['To'] = ', '.join(destinataires)
    msg['Subject'] = _une_ligne(objet) or '(sans objet)'
    msg['Date'] = formatdate(localtime=True)
    msg['Message-ID'] = make_msgid(domain=domaine)
    if cfg.get('repondre_a'):
        msg['Reply-To'] = cfg['repondre_a']
    signature = signature or {}
    lignes = signature.get('lignes')
    if lignes is None:
        lignes = lignes_texte(signature.get('texte'))
    texte_signature = signature_texte(lignes)
    texte = (texte or '').rstrip()
    msg.set_content(texte + (f'\n\n{texte_signature}' if texte_signature else '') + '\n')
    logo = signature.get('logo')
    if logo or mise_en_forme(lignes):
        cid = make_msgid(domain=domaine) if logo else ''
        fin = bloc_signature(lignes, (f'cid:{cid[1:-1]}', logo[1], logo[2]) if logo else None,
                             signature.get('position') or 'gauche', cfg.get('nom', ''))
        msg.add_alternative(page_html(texte, fin), subtype='html')
        if logo:
            msg.get_payload()[1].add_related(logo[0], maintype='image', subtype='png', cid=cid, disposition='inline',
                                             filename='logo.png')
    for nom, data, mime in pieces:
        principal, _, sous_type = mime.partition('/')
        msg.add_attachment(data, maintype=principal, subtype=sous_type or 'octet-stream', filename=nom)
    port = int(cfg.get('port') or 587)
    contexte = ssl.create_default_context()
    try:
        if cfg.get('securite') == 'ssl':
            serveur = smtplib.SMTP_SSL(cfg['host'], port, timeout=25, context=contexte)
        else:
            serveur = smtplib.SMTP(cfg['host'], port, timeout=25)
        with serveur:
            serveur.ehlo()
            if cfg.get('securite') == 'starttls':
                serveur.starttls(context=contexte)
                serveur.ehlo()
            if cfg.get('user'):
                _identifier(serveur, cfg['user'], cfg.get('password', ''))
            serveur.send_message(msg, to_addrs=list(destinataires) + list(cci))
    except (smtplib.SMTPException, OSError, UnicodeError) as e:
        raise CourrielErreur(_expliquer(e, cfg)) from None


def _identifier(serveur, user, password):
    """S'identifie auprès du serveur d'envoi.

    Le module smtplib de Python n'accepte que des identifiants en ASCII : un mot de passe comportant é, è, à, ç, €…
    provoquait une erreur interne au lieu d'un envoi. Dans ce cas, l'identification est faite ici, en UTF-8, comme
    le prévoit la méthode PLAIN (RFC 4616) ; à défaut, avec la méthode LOGIN.
    """
    try:
        (user + password).encode('ascii')
    except UnicodeEncodeError:
        pass
    else:
        return serveur.login(user, password)
    serveur.ehlo_or_helo_if_needed()
    if not serveur.has_extn('auth'):
        raise smtplib.SMTPNotSupportedError("SMTP AUTH extension not supported by server.")
    proposees = serveur.esmtp_features['auth'].upper().split()
    b64 = lambda t: base64.b64encode(t.encode('utf-8')).decode('ascii')       # noqa: E731
    if 'PLAIN' in proposees:
        code, reponse = serveur.docmd('AUTH', 'PLAIN ' + b64(f'\0{user}\0{password}'))
    elif 'LOGIN' in proposees:
        code, reponse = serveur.docmd('AUTH', 'LOGIN')
        if code == 334:
            code, reponse = serveur.docmd(b64(user))
        if code == 334:
            code, reponse = serveur.docmd(b64(password))
    else:
        raise smtplib.SMTPException('Aucune méthode d\'identification commune avec le serveur.')
    if code not in (235, 503):              # 235 : identifié ; 503 : déjà identifié
        raise smtplib.SMTPAuthenticationError(code, reponse)
    return code, reponse
