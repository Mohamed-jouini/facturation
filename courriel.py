"""Envoi d'e-mails par SMTP et modèles de messages (aucune dépendance à l'application)."""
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


def _expliquer(e, cfg):
    hote = f"{cfg.get('host')}:{cfg.get('port')}"
    if isinstance(e, smtplib.SMTPAuthenticationError):
        return "Identifiant ou mot de passe refusé par le serveur d'envoi."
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


def envoyer(cfg, destinataires, objet, texte, pieces=(), cci=()):
    """Envoie un message texte avec pièces jointes [(nom, octets, type MIME)].

    cfg : host, port, securite ('starttls' | 'ssl' | 'aucune'), user, password,
          expediteur (adresse), nom (nom affiché), repondre_a (facultatif).
    """
    if not cfg.get('host') or not cfg.get('expediteur'):
        raise CourrielErreur("L'envoi d'e-mails n'est pas configuré (Paramètres → E-mail).")
    if not destinataires:
        raise CourrielErreur('Aucun destinataire.')
    msg = EmailMessage()
    msg['From'] = formataddr((_une_ligne(cfg.get('nom', ''), 80), cfg['expediteur']))
    msg['To'] = ', '.join(destinataires)
    msg['Subject'] = _une_ligne(objet) or '(sans objet)'
    msg['Date'] = formatdate(localtime=True)
    msg['Message-ID'] = make_msgid(domain=cfg['expediteur'].rsplit('@', 1)[-1])
    if cfg.get('repondre_a'):
        msg['Reply-To'] = cfg['repondre_a']
    msg.set_content(texte or '')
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
                serveur.login(cfg['user'], cfg.get('password', ''))
            serveur.send_message(msg, to_addrs=list(destinataires) + list(cci))
    except (smtplib.SMTPException, OSError) as e:
        raise CourrielErreur(_expliquer(e, cfg)) from None
