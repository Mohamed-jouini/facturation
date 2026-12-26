"""Envoi d'e-mails par SMTP et modèles de messages (aucune dépendance à l'application)."""
import base64
import html
import re
import smtplib
import socket
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid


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


def page_html(texte, signature, cid, largeur, hauteur, nom=''):
    """Version HTML du message : le même texte, la signature, puis le logo, joint au message et appelé par « cid: ».

    largeur, hauteur : celles du fichier du logo ; il est affiché à 200 × 60 au plus (deux fois moins que le fichier,
    pour rester net sur les écrans fins). nom : texte montré à la place du logo quand les images sont bloquées.
    """
    echelle = min(1, 200 / largeur, 60 / hauteur)
    l, h = max(1, round(largeur * echelle)), max(1, round(hauteur * echelle))
    bloc_signature = f'<div style="margin-top:16px;color:#3A4030">{_en_html(signature)}</div>' if signature else ''
    return ('<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"></head>'
            '<body style="margin:0;padding:0;background:#ffffff">'
            '<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.5;color:#222222">'
            f'{_en_html(texte)}{bloc_signature}'
            f'<div style="margin-top:12px"><img src="cid:{cid}" width="{l}" height="{h}" alt="{html.escape(nom)}" '
            f'style="display:block;border:0;width:{l}px;height:{h}px"></div>'
            '</div></body></html>')


def envoyer(cfg, destinataires, objet, texte, pieces=(), cci=(), signature=None):
    """Envoie un message texte avec pièces jointes [(nom, octets, type MIME)].

    cfg : host, port, securite ('starttls' | 'ssl' | 'aucune'), user, password,
          expediteur (adresse), nom (nom affiché), repondre_a (facultatif).
    signature : {'texte': …, 'logo': (octets PNG, largeur, hauteur) ou None}, ajoutée à la fin du message. Avec un
          logo, le message a aussi une version HTML où le logo s'affiche sous la signature ; le texte seul reste
          lisible partout.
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
    texte_signature = (signature.get('texte') or '').strip()
    texte = (texte or '').rstrip()
    msg.set_content(texte + (f'\n\n{texte_signature}' if texte_signature else '') + '\n')
    if signature.get('logo'):
        png, largeur, hauteur = signature['logo']
        cid = make_msgid(domain=domaine)
        msg.add_alternative(page_html(texte, texte_signature, cid[1:-1], largeur, hauteur, cfg.get('nom', '')),
                            subtype='html')
        msg.get_payload()[1].add_related(png, maintype='image', subtype='png', cid=cid, disposition='inline',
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
