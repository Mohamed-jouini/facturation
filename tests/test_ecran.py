"""Affichage sur téléphone, tablette et ordinateur, mesuré dans un vrai navigateur.

Les écrans de l'application sont placés dans des cadres de 320, 380, 768 et 1280 px de large, à l'intérieur
d'une seule page ouverte par Chrome, Edge ou Chromium sans interface (le navigateur qui fabrique déjà les PDF).
Dans chaque cadre, un petit script relève ce qui dépasse de l'écran ou de sa carte, la taille des champs,
l'état du menu et la forme des tableaux. Le menu coulissant, les fenêtres d'action et l'ajout d'une ligne de
facture sont essayés pour de vrai, animation comprise.

Pourquoi des cadres : sous Windows, le navigateur sans interface refuse une fenêtre de moins de 500 px.
Un cadre de 380 px donne à la page exactement l'écran d'un téléphone (les règles @media s'y appliquent).
"""
import base64
import html
import http.server
import io
import json
import os
import pathlib
import re
import struct
import subprocess
import tempfile
import threading
import time
import zlib
from datetime import date, timedelta

from outils import Banc, doc_id, post

b = Banc()
A, check = b.A, b.check
import pdf  # noqa: E402

J = date.today()
AN = str(J.year)
jour = lambda n: (J + timedelta(days=n)).isoformat()   # noqa: E731

# ═══ Une société avec des données réalistes, aux libellés volontairement longs ═══
c = b.admin()
post(c, '/parametres', {'raison_sociale': 'Société Tunisienne de Distribution et de Services Informatiques', 'matricule_fiscal': '1234567A/A/M/000',
                        'adresse': '12 rue du Lac Léman, immeuble Les Jasmins, Les Berges du Lac 2, 1053 Tunis', 'tel': '+216 71 000 000',
                        'email': 'comptabilite@exemple-distribution.tn', 'rib': 'Banque Exemple — 08 000 0001234567890 12',
                        'mention_legale': 'Paiement à 30 jours. Pénalités de retard selon la réglementation en vigueur.',
                        'timbre': '1.000', 'tva_rates': '0,7,13,19', 'exercice_courant': AN, 'rs_rates': '0.5,1,1.5,3', 'delai_paiement': '30'})
post(c, '/exercices/new', {'annee': AN, 'libelle': f'Exercice comptable {AN}', 'actif': 'on'})
post(c, '/clients/new', {'raison_sociale': "Ministère de l'Équipement, de l'Habitat et de l'Aménagement du Territoire", 'matricule_fiscal': '7654321B/A/M/000',
                         'adresse': 'Avenue Habib Chatti, Cité Jardins, 1002 Tunis Belvédère', 'email': 'direction.achats@exemple-ministere.tn',
                         'tel': '+216 71 111 222', 'rs_taux': '1.5'})
post(c, '/clients/new', {'raison_sociale': 'Clinique El Amen', 'email': 'compta@exemple.tn'})
post(c, '/fournisseurs/new', {'raison_sociale': 'Fournisseur Beta Électronique et Câblage', 'matricule_fiscal': '1112223C/A/M/000', 'rs_taux': '1',
                              'adresse': 'Zone industrielle Poudrière 2, 3000 Sfax'})
post(c, '/articles/new', {'designation': 'Switch manageable 24 ports Gigabit avec alimentation redondante', 'reference': 'SW24-POE-REDONDANT',
                          'prix_vente': '620', 'prix_achat': '480,500', 'tva': '19', 'unite': 'pièce', 'actif': 'on'})
post(c, '/articles/new', {'designation': 'Formation (la journée)', 'prix_vente': '250', 'prix_achat': '0', 'tva': '7', 'actif': 'on'})
T = {r['raison_sociale'][:8]: r['id'] for r in b.rows("SELECT id, raison_sociale FROM tiers")}
MINISTERE, CLINIQUE, BETA = T['Ministèr'], T['Clinique'], T['Fourniss']


def creer(type_, tiers, quand, lignes, **extra):
    data = {'type': type_, 'client_id': tiers, 'exercice': AN, 'date_doc': quand}
    for i, (d, qte, pu, tva) in enumerate(lignes):
        data.update({f'desc_{i}': d, f'qte_{i}': str(qte), f'pu_{i}': str(pu), f'tva_{i}': str(tva)})
    data.update(extra)
    return doc_id(post(c, '/documents/new', data))


FA = creer('facture', MINISTERE, jour(-45), [('Switch manageable 24 ports Gigabit avec alimentation redondante, livré et installé sur site', 3, 620, 19),
                                              ('Installation et configuration', 4, 180, 19), ('Formation (la journée)', 2, 250, 7)],
           rs_taux='1.5', notes='Commande n° 2026/118 — livraison au magasin central, réception par M. Ben Salah.')
post(c, f'/documents/{FA}/reglements', {'montant': '1000', 'mode': 'virement', 'reference': 'VIR-2026-000417', 'date_reglement': jour(-10),
                                        'note': 'Premier acompte reçu par virement bancaire', 'avec_retenue': 'on'})
creer('facture', CLINIQUE, jour(-3), [('Maintenance annuelle', 1, 1200, 19)])
creer('devis', CLINIQUE, jour(-1), [('Câblage réseau', 1, 3400, 19)])
creer('achat', BETA, jour(-20), [('Lot de câbles et connecteurs', 10, 48.5, 19)], numero='FB-2026-00917', rs_taux='1')
post(c, '/utilisateurs/new', {'username': 'sami.comptable', 'nom': 'Sami Ben Abdallah, comptable', 'role': 'utilisateur',
                              'password': 'Saisie-Code-22', 'confirmation': 'Saisie-Code-22'})


def image_png(largeur, hauteur, rvba):
    """Une image PNG unie, fabriquée à la main (ni bibliothèque d'images ni fichier d'essai à embarquer)."""
    def bloc(nom, contenu):
        return struct.pack('>I', len(contenu)) + nom + contenu + struct.pack('>I', zlib.crc32(nom + contenu) & 0xFFFFFFFF)
    lignes = (b'\x00' + bytes(rvba) * largeur) * hauteur
    return (b'\x89PNG\r\n\x1a\n' + bloc(b'IHDR', struct.pack('>IIBBBBB', largeur, hauteur, 8, 6, 0, 0, 0))
            + bloc(b'IDAT', zlib.compress(lignes)) + bloc(b'IEND', b''))


# Le logo de la société : une bande dorée de 480 × 96 px. Les pages étant ouvertes comme des fichiers, l'image y est intégrée.
LOGO = image_png(480, 96, (221, 187, 124, 255))
LOGO_INTEGRE = 'data:image/png;base64,' + base64.b64encode(LOGO).decode()
r = post(c, '/upload-logo', {'logo_file': (io.BytesIO(LOGO), 'logo.png')}, content_type='multipart/form-data')
# Signature des e-mails : mise en forme, logo à sa gauche — le modèle « logo | nom, fonction, coordonnées », avec une longue dernière ligne
post(c, '/parametres/email', {'email_signature_position': 'gauche', 'email_signature_html': (
    '<b><i><span style="font-family:Garamond,serif;color:#1F3864;font-size:10pt">Prénom Nom</span></i></b>'
    '<div><i>Responsable commercial</i></div><div>Mobile : +216 00 000 000 – E-mail : commercial@exemple-distribution.tn</div>')})
SIGNATURE_ZONE = ('<span style="color:#1f3864;font-family:Garamond,Georgia,\'Times New Roman\',serif;font-size:13px"><b><i>Prénom Nom</i></b></span>'
                  '<br><i>Responsable commercial</i><br>Mobile : +216 00 000 000 – E-mail : commercial@exemple-distribution.tn')
LOGO_COURRIEL = 'data:image/png;base64,' + base64.b64encode(c.get('/logo/logo-courriel.png').data).decode()   # le logo des e-mails (aperçu de la signature)
# Factures scannées en attente de vérification (leur lecture est contrôlée dans test_lecture.py) : une photo déjà lue, d'un
# fournisseur absent de la liste — le formulaire propose de le créer —, et un PDF que rien n'a pu lire. Noms et raisons longs.
SCAN = image_png(1240, 1754, (250, 250, 248, 255))          # une feuille A4 à 150 points par pouce
TEXTE_SCAN = '\n'.join(['Établissements Ben Exemple et Fils — Menuiserie Aluminium et Vitrerie du Cap Bon', "45 rue de l'Artisanat, 8000 Nabeul",
                        'MF : 1357913/N/A/C/000', f'FACTURE N° 2026/0047-MENUISERIE   Nabeul, le {(J - timedelta(days=5)).strftime("%d/%m/%Y")}',
                        'Total H.T.   2 450,000', 'T.V.A. 7%   171,500', 'Timbre   1,000', 'Net à payer TTC   2 622,500'])
b.sql("""INSERT INTO scans (nom, mime, taille, contenu, etat, moyen, texte, ajoute_par) VALUES (%s, 'image/png', %s, %s, 'lu', 'image', %s, 'sami.comptable')""",
      ('Photo de la facture du menuisier prise au téléphone le 27 décembre.png', len(SCAN), SCAN, TEXTE_SCAN))
b.sql("""INSERT INTO scans (nom, mime, taille, contenu, etat, remarque, ajoute_par) VALUES ('scan-imprimante-du-bureau-0042.pdf', 'application/pdf', 22, %s, 'illisible', %s, 'admin')""",
      (b'%PDF-1.4 essai des ecrans', "l'outil qui change un PDF en images (pdftoppm) n'est pas installé sur le serveur"))
SCAN_LU, SCAN_ILLISIBLE = (s['id'] for s in b.rows("SELECT id FROM scans ORDER BY id"))
SCAN_INTEGRE = 'data:image/png;base64,' + base64.b64encode(SCAN).decode()
integrer_logo = lambda page: re.sub(r'src="/logo/logo-courriel\.png\?[^"]*"', f'src="{LOGO_COURRIEL}"',   # noqa: E731
                                    re.sub(r'src="/logo/logo\.png\?v=\d+p?"', f'src="{LOGO_INTEGRE}"',
                                           re.sub(r'<img src="/scans/\d+/fichier"', f'<img src="{SCAN_INTEGRE}"', page)))
pf = b.plateforme()
anonyme = A.app.test_client()
check('données de démonstration en place', b.one("SELECT COUNT(*) n FROM documents")['n'] == 4 and b.one("SELECT COUNT(*) n FROM reglements")['n'] >= 1
      and r.status_code == 200 and b.one("SELECT logo_url u FROM societe")['u'].startswith('/logo/logo.png'))
check("logo envoyé sans préparation : le logiciel l'a vérifié lui-même et le tient pour prêt (adresse marquée « p »)",
      re.fullmatch(r'/logo/logo\.png\?v=\d+p', b.one("SELECT logo_url u FROM societe")['u']) is not None, b.one("SELECT logo_url u FROM societe")['u'])

# ═══ Les écrans à mesurer ═══
SOCIETE = ['/', '/documents?type=facture', '/documents?type=devis', '/documents?type=achat', f'/documents/{FA}', f'/documents/{FA}/edit',
           '/documents/new?type=facture', '/documents/new?type=achat', '/clients', '/clients/new', f'/clients/{MINISTERE}/edit',
           f'/clients/{MINISTERE}/releve', '/fournisseurs', '/articles', '/articles/new', '/echeancier', '/retenues', '/tva', '/exports',
           '/parametres', '/utilisateurs', '/exercices', '/journal', '/compte', f'/scans/{SCAN_LU}/new', f'/scans/{SCAN_ILLISIBLE}/new']
CONSOLE = ['/plateforme', '/plateforme/societes/test', '/plateforme/operateurs', '/plateforme/journal', '/plateforme/compte']
CONNEXION = ['/login', '/plateforme/login']
pages, illisibles = {}, []
for client, urls in ((c, SOCIETE), (pf, CONSOLE), (anonyme, CONNEXION)):
    for u in urls:
        r = client.get(u)
        if r.status_code != 200:
            illisibles.append((u, r.status_code))
        pages[u] = integrer_logo(r.text)
check(f'les {len(pages)} écrans répondent', illisibles == [], illisibles)
# La page « introuvable » du logiciel (adresse sans fiche, code 404) : mesurée comme les autres sur téléphone
pages['/documents/999999'] = integrer_logo(c.get('/documents/999999').text)
IMPRIME = integrer_logo(c.get(f'/documents/{FA}/pdf').text)        # la facture telle qu'on l'imprime (feuille A4)
# Deux autres factures, créées après la lecture des écrans (elles n'y figurent donc pas) : 12 lignes, à resserrer
# pour tenir sur une feuille, et 40 lignes, qui en demandent plusieurs
IMPRIME_12, IMPRIME_40 = (integrer_logo(c.get('/documents/%d/pdf' % creer(
    'facture', CLINIQUE, jour(-2), [(f'Prestation numéro {i + 1}', 1, 100, 19) for i in range(n)], avec_timbre='on')).text) for n in (12, 40))
# En plus grand, un échantillon suffit : la mise en page ne dépend plus de l'écran
GRANDS = ['/', '/documents?type=facture', f'/documents/{FA}', '/documents/new?type=facture', '/clients', '/tva', '/parametres', '/utilisateurs',
          '/compte', '/plateforme', '/plateforme/societes/test', '/login', '/documents?type=achat', f'/scans/{SCAN_LU}/new']
LARGEURS = {320: list(pages), 380: list(pages), 768: GRANDS, 1280: GRANDS}

# ═══ Scripts de mesure, ajoutés à la fin de chaque page ═══
RELEVE = r"""
  function releve() {
    var d = document, vw = d.documentElement.clientWidth, hors = [], petits = [], glisse = [];
    d.querySelectorAll('.content *, .barre *, .flash-zone *, .carte *').forEach(function (e) {
      var r = e.getBoundingClientRect();
      if (!r.width || !r.height) return;
      if (e.closest('details:not([open])') && !e.closest('summary')) return;      // contenu d'une fenêtre repliée
      if (e.closest('svg') && e.tagName.toLowerCase() !== 'svg') return;          // tracés d'un dessin
      // zone à faire glisser de côté : admise seulement pour la ligne des douze mois
      if (/auto|scroll/.test(getComputedStyle(e).overflowX) && e.scrollWidth > e.clientWidth + 1 && !e.matches('.mois-liens, .mois'))
        glisse.push(e.tagName.toLowerCase() + '.' + String(e.className).trim().split(/\s+/).join('.') + ' ' + e.scrollWidth + '>' + e.clientWidth);
      var a = e.parentElement, defile = false, carte = null;
      while (a && a !== d.body) {
        var s = getComputedStyle(a);
        if (/auto|scroll/.test(s.overflowX) && a.scrollWidth > a.clientWidth + 1) defile = true;   // zone qui défile exprès
        if (!carte && a.classList.contains('card')) carte = a;
        a = a.parentElement;
      }
      var limite = carte ? Math.min(carte.getBoundingClientRect().right, vw) : vw;
      if (getComputedStyle(e).position === 'fixed') limite = vw;
      if (!defile && (r.right > limite + 1 || r.left < -1))
        hors.push(e.tagName.toLowerCase() + '.' + String(e.className).trim().split(/\s+/).join('.') + ' ' + Math.round(r.left) + '>' + Math.round(r.right) + '/' + Math.round(limite));
      if (/^(INPUT|SELECT|TEXTAREA)$/.test(e.tagName) && !/^(checkbox|radio|hidden|file)$/.test(e.type) && parseFloat(getComputedStyle(e).fontSize) < 16)
        petits.push(e.name || e.type);
    });
    var side = d.querySelector('.side'), barre = d.querySelector('.barre'), ligne = d.querySelector('table.t-cartes tbody tr');
    var secondaires = Array.prototype.map.call(d.querySelectorAll('.m-non'), function (e) { return getComputedStyle(e).display; });
    return { l: innerWidth, page: d.documentElement.scrollWidth, n: hors.length, hors: hors.slice(0, 6), petits: petits.slice(0, 6), glisse: glisse.slice(0, 4),
             secondaires: secondaires.filter(function (v, i) { return secondaires.indexOf(v) === i; }),
             fiches: d.querySelectorAll('table.t-cartes').length, ligne: ligne ? getComputedStyle(ligne).display : null,
             barre: barre ? getComputedStyle(barre).display : null,
             menu: side ? [getComputedStyle(side).visibility, Math.round(side.getBoundingClientRect().left), getComputedStyle(side).position] : null };
  }
  function noter(r) { parent.document.getElementById('mesures').textContent += JSON.stringify([window.frameElement.id, r]) + '\n'; }
"""
MESURE = '<script>(function () {' + RELEVE + ' noter(releve()); })();</script>'

# Menu coulissant : deux ouvertures et fermetures, avec le temps de l'animation (0,22 s)
MENU = '<script>(function () {' + RELEVE + r"""
  var d = document, bouton = d.querySelector('.burger'), side = d.querySelector('.side'), r = { cycles: [], images: 0 }, n = 0;
  function pose() { return [getComputedStyle(side).visibility, Math.round(side.getBoundingClientRect().left), bouton.getAttribute('aria-expanded')]; }
  requestAnimationFrame(function f() { r.images++; requestAnimationFrame(f); });
  r.avant = pose();          // état de départ, calculé avant le premier appui (sinon la première ouverture n'a rien à animer)
  (function tour() {
    bouton.click();
    var depart = pose();
    setTimeout(function () {
      var ouvert = pose();
      if (n === 0) { d.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' })); } else { d.querySelector('.voile').click(); }
      setTimeout(function () {
        r.cycles.push({ depart: depart, ouvert: ouvert, ferme: pose() });
        if (++n < 2) { tour(); } else { noter(r); }
      }, 700);
    }, 700);
  })();
})();</script>"""

# Saisie d'une facture : une ligne ajoutée reçoit ses libellés et ne dépasse pas ; la retirer en laisse une
LIGNE = '<script>(function () {' + RELEVE + r"""
  var d = document, table = d.querySelector('table.t-cartes'), avant = table.tBodies[0].rows.length;
  d.querySelector('.btn-add-ligne').click();
  setTimeout(function () {
    var lignes = table.tBodies[0].rows, derniere = lignes[lignes.length - 1], r = releve();
    r.avant = avant; r.apres = lignes.length;
    r.libelles = Array.prototype.map.call(derniere.cells, function (c) { return c.getAttribute('data-label') || ''; });
    r.modele = Array.prototype.map.call(lignes[0].cells, function (c) { return c.getAttribute('data-label') || ''; });
    r.retirer = getComputedStyle(derniere.querySelector('.btn-del-ligne'), '::after').content;
    derniere.querySelector('.btn-del-ligne').click();
    r.fin = table.tBodies[0].rows.length;
    noter(r);
  }, 200);
})();</script>"""

# Fenêtres d'action (« Envoyer », mot de passe d'un compte) : en bas de l'écran, entières, refermées par un appui en dehors
FENETRE = '<script>(function () {' + RELEVE + r"""
  var d = document, det = d.querySelector('details.pop, details.pw'), r = {};
  det.querySelector('summary').click();
  var boite = det.querySelector('.boite') || det.querySelector('form'), z = boite.getBoundingClientRect();
  r.ouverte = det.open; r.position = getComputedStyle(boite).position;
  r.zone = [Math.round(z.left), Math.round(z.right), Math.round(z.top), Math.round(z.bottom)]; r.ecran = [innerWidth, innerHeight];
  r.hors = releve().n;
  boite.click(); r.resteOuverte = det.open;                 // un appui dans la fenêtre ne la referme pas
  d.querySelector('.content').click(); r.refermee = !det.open;
  noter(r);
})();</script>"""

# Fenêtre « Nouvel exercice » : plus haute que l'écran d'un téléphone, elle doit défiler et non être coupée
MODALE = '<script>(function () {' + RELEVE + r"""
  var d = document, fond = d.getElementById('modalNew'), r = {};
  fond.classList.add('open');
  var m = fond.querySelector('.modal').getBoundingClientRect();
  r.haut = Math.round(m.top); r.bas = Math.round(m.bottom); r.ecran = innerHeight; r.defile = getComputedStyle(fond).overflowY;
  r.contenu = fond.scrollHeight; r.gauche = Math.round(m.left); r.droite = Math.round(m.right); r.largeur = innerWidth;
  fond.scrollTop = fond.scrollHeight;
  r.basApresDefilement = Math.round(fond.querySelector('.modal').getBoundingClientRect().bottom);
  noter(r);
})();</script>"""

# Import d'un logo (Paramètres) : l'image choisie est préparée dans le navigateur — marges retirées, passage en clair —,
# montrée sur fond noir, puis envoyée. Les images d'essai sont dessinées sur place.
LOGO_ESSAI = '<script>(async function () {' + RELEVE + r"""
  var d = document, r = {};
  function dessiner(w, h, fond, x, y, lw, lh, couleur) {
    var c = d.createElement('canvas'); c.width = w; c.height = h;
    var g = c.getContext('2d');
    if (fond) { g.fillStyle = fond; g.fillRect(0, 0, w, h); }
    g.fillStyle = couleur; g.fillRect(x, y, lw, lh);
    return c.toDataURL('image/png');
  }
  function point(toile, x, y) { return Array.prototype.slice.call(toile.getContext('2d').getImageData(x, y, 1, 1).data); }
  try {
    // 1. Un logo bleu foncé, petit, au milieu d'une grande image transparente (le cas le plus courant)
    var marges = dessiner(600, 400, null, 150, 180, 200, 40, '#1E4FA3');
    var a = await preparerLogo(marges, false), b = await preparerLogo(marges, true);
    r.marges = { taille: [a.largeur, a.hauteur], origine: a.origine, transparent: a.transparent, fonce: a.fonce, recadre: a.recadre,
                 clair: [a.clair, b.clair], couleurs: point(a.toile, 100, 20), enClair: point(b.toile, 100, 20), tailleClair: [b.largeur, b.hauteur] };
    // 2. Un logo déjà clair et bien cadré : rien à signaler
    var c1 = await preparerLogo(dessiner(300, 100, null, 5, 3, 290, 94, '#F1E9DB'), false);
    r.clair = { taille: [c1.largeur, c1.hauteur], fonce: c1.fonce, recadre: c1.recadre, transparent: c1.transparent };
    // 3. Une image à fond plein (comme une photo du logo sur fond blanc) : recadrée, mais jamais passée en clair
    var p1 = await preparerLogo(dessiner(300, 200, '#FFFFFF', 40, 60, 100, 50, '#000000'), true);
    r.plein = { taille: [p1.largeur, p1.hauteur], transparent: p1.transparent, fonce: p1.fonce, clair: p1.clair, couleurs: point(p1.toile, 10, 10) };
    // 4. Une très grande image : ramenée à 1200 px de côté
    var g1 = await preparerLogo(dessiner(3000, 600, '#B8914F', 0, 0, 1, 1, '#B8914F'), false);
    r.grande = { origine: g1.origine, taille: [g1.largeur, g1.hauteur] };
    // Version de la signature des e-mails (fond blanc, 400 × 120 au plus) : un logo clair y est repassé en olive
    var e1 = logoPourCourriel(c1), e2 = logoPourCourriel(g1), e3 = logoPourCourriel(a);
    r.courriel = { clair: [e1.width, e1.height, point(e1, 145, 47)], grande: [e2.width, e2.height], fonce: point(e3, 100, 20) };
    // 5. Le parcours à l'écran : fichier choisi → aperçu sur fond olive → envoi de l'image préparée
    var fichier = new File([await (await fetch(marges)).blob()], 'mon logo.png', { type: 'image/png' });
    var choix = new DataTransfer(); choix.items.add(fichier);
    d.getElementById('logoFile').files = choix.files;
    logoEnCours = apercuLogo(true); await logoEnCours;
    r.ecran = { visible: !d.getElementById('logoEssai').hidden, coche: d.getElementById('logoClair').checked,
                info: d.getElementById('logoInfo').textContent, conseil: d.getElementById('logoClairConseil').textContent,
                apercu: d.getElementById('logoApercu').src.slice(0, 22), ligne: getComputedStyle(d.getElementById('logoClairLigne')).display,
                fond: getComputedStyle(d.querySelector('#logoEssai .apercu-logo')).backgroundColor };
    r.hors = releve().n;                                   // aperçu affiché : rien ne dépasse d'un écran de téléphone
    var envoi = null;
    window.fetch = async function (adresse, o) {
      envoi = { adresse: adresse, methode: o.method, fichier: o.body.get('logo_file'), prepare: o.body.get('prepare'),
                courriel: o.body.get('logo_courriel') };
      return { json: async function () { return { ok: false, error: 'essai' }; } };
    };
    window.alert = function (texte) { r.alerte = texte; };
    await uploadLogo();
    var recu = await createImageBitmap(envoi.fichier);
    r.envoi = { adresse: envoi.adresse, methode: envoi.methode, nom: envoi.fichier.name, type: envoi.fichier.type, taille: [recu.width, recu.height],
                prepare: envoi.prepare };
    if (envoi.courriel) {
      var image = await createImageBitmap(envoi.courriel), toile = d.createElement('canvas');
      toile.width = image.width; toile.height = image.height; toile.getContext('2d').drawImage(image, 0, 0);
      r.envoi.courriel = { taille: [image.width, image.height], couleur: point(toile, 100, 20), nom: envoi.courriel.name };
    }
    // Case décochée : le logo part recadré, dans ses couleurs d'origine
    d.getElementById('logoClair').checked = false;
    logoEnCours = apercuLogo(false); await logoEnCours;
    r.decoche = { clair: logoPret.clair, taille: [logoPret.largeur, logoPret.hauteur], couleurs: point(logoPret.toile, 100, 20) };
    // Logo actuel : montré sur l'olive de l'en-tête, à la même proportion (80 × 24 mm)
    var actuel = d.querySelector('.apercu-logo img:not(#logoApercu)');
    r.actuel = { taille: [actuel.getBoundingClientRect().width, actuel.getBoundingClientRect().height],
                 fond: getComputedStyle(actuel.parentElement).backgroundColor, retirer: !!d.querySelector('button[onclick^="retirerLogo"]') };
  } catch (e) { r.erreur = String(e && e.stack || e); }
  noter(r);
})();</script>"""

# Signature des e-mails (Paramètres) : la zone de saisie mise en forme, l'aperçu avec le logo à gauche du texte, puis
# le parcours — un collage passe par le serveur (ici remplacé par une réponse toute faite) avant d'entrer dans la zone,
# les boutons mettent en forme, la signature rejoint le formulaire à l'envoi.
SIGNATURE_ESSAI = '<script>(async function () {' + RELEVE + r"""
  var d = document, r = {};
  function boite(e) { var z = e.getBoundingClientRect(); return [Math.round(z.left), Math.round(z.top), Math.round(z.right), Math.round(z.bottom)]; }
  function attendre(ms) { return new Promise(function (ok) { setTimeout(ok, ms); }); }
  function curseurALaFin(e) { var s = getSelection(); s.selectAllChildren(e); s.collapseToEnd(); }
  try {
    var zone = d.getElementById('signature'), apercu = d.getElementById('apercuSignature'), champ = d.getElementById('signatureHtml');
    var choix = d.getElementById('signaturePosition'), boutons = d.querySelectorAll('.outils-signature button');
    // 1. Telle qu'enregistrée : la zone de saisie, et l'aperçu — le bloc des e-mails, logo à gauche du texte
    var img = apercu.querySelector('img'), cases = apercu.querySelectorAll('td');
    await attendre(300);                                    // le temps que le logo de l'aperçu soit lu
    r.zone = { html: zone.innerHTML, police: getComputedStyle(zone).fontFamily, taille: getComputedStyle(zone).fontSize, modifiable: zone.isContentEditable,
               champ: [champ.disabled, champ.name], position: choix.value, boutons: Array.prototype.map.call(boutons, function (b) { return b.textContent.trim(); }) };
    r.apercu = { logo: boite(img), texte: boite(cases[1]), cadre: boite(apercu), image: [img.naturalWidth, img.naturalHeight],
                 bordure: getComputedStyle(cases[1]).borderBottomWidth, tableau: Math.round(apercu.querySelector('table').getBoundingClientRect().width),
                 lignes: cases[1].innerHTML.split('<br>').length, gras: getComputedStyle(cases[1].querySelector('b')).fontWeight,
                 lien: [cases[1].querySelector('a').getAttribute('href'), getComputedStyle(cases[1].querySelector('a')).textDecorationLine],
                 sansErreur: d.getElementById('apercuSignatureErreur').hidden, vide: d.getElementById('apercuSignatureVide').hidden };
    r.hors = releve().n;
    // 2. Collage d'un texte mis en forme : envoyé au serveur sans ses commentaires, styles ni images ; la réponse entre dans la zone
    var demandes = [];
    window.fetch = async function (adresse, o) {
      demandes.push({ adresse: adresse, methode: o.method, html: o.body.get('html'), position: o.body.get('position') });
      var n = demandes.length;
      return { ok: true, json: async function () { return { html: n === 1 ? '<b>Collé</b><br>Deuxième ligne' : 'relu', images: n === 1, apercu: '<div>aperçu ' + n + '</div>' }; } };
    };
    zone.innerHTML = ''; zone.focus(); curseurALaFin(zone);
    var presse = new DataTransfer();
    presse.setData('text/html', '<html><head><style>p { color: red }</style></head><body><!--StartFragment--><p><b>Collé</b></p>'
                                + '<img src="data:image/png;base64,AAAA"><p>Deuxième ligne</p><!--EndFragment--></body></html>');
    presse.setData('text/plain', 'Collé\nDeuxième ligne');
    zone.dispatchEvent(new ClipboardEvent('paste', { clipboardData: presse, bubbles: true, cancelable: true }));
    await attendre(900);                                    // réponse du serveur, puis aperçu demandé 0,3 s après
    r.collage = { demande: demandes[0], zone: zone.innerHTML, note: !d.getElementById('signatureImages').hidden, demandes: demandes.length,
                  suite: demandes[1] && demandes[1].html, apercu: apercu.innerHTML };
    // 3. Serveur injoignable : le texte seul du collage est repris
    var relais = window.fetch;
    window.fetch = function () { return Promise.reject(new Error('panne')); };
    zone.innerHTML = ''; zone.focus(); curseurALaFin(zone);
    zone.dispatchEvent(new ClipboardEvent('paste', { clipboardData: presse, bubbles: true, cancelable: true }));
    await attendre(500);
    r.panne = zone.innerText.replace(/\s+/g, ' ').trim();
    window.fetch = relais;
    // Collage d'une image seule : rien n'entre dans la zone, et la page dit d'où vient le logo
    zone.innerHTML = 'Texte en place'; curseurALaFin(zone);
    var image = new DataTransfer();
    image.items.add(new File([new Uint8Array([137, 80, 78, 71])], 'logo.png', { type: 'image/png' }));
    d.getElementById('signatureImages').hidden = true;
    zone.dispatchEvent(new ClipboardEvent('paste', { clipboardData: image, bubbles: true, cancelable: true }));
    await attendre(100);
    r.image = { zone: zone.innerHTML, note: !d.getElementById('signatureImages').hidden, demandes: demandes.length };
    // 4. Boutons : gras sur la sélection ; « Retirer la mise en forme » sans sélection porte sur toute la signature
    zone.innerHTML = 'Prénom Nom<div><i>Fonction</i></div>'; zone.focus();
    var plage = d.createRange(); plage.selectNodeContents(zone.firstChild);
    getSelection().removeAllRanges(); getSelection().addRange(plage);
    boutons[0].click();
    r.gras = zone.innerHTML;
    curseurALaFin(zone); boutons[3].click();
    r.retire = zone.innerHTML;
    // 5. Envoi du formulaire : la signature le rejoint (champ caché, inactif jusque-là)
    zone.innerHTML = '<i>À enregistrer</i>';
    var formulaire = zone.closest('form');
    formulaire.addEventListener('submit', function (e) { e.preventDefault(); });
    formulaire.dispatchEvent(new Event('submit', { cancelable: true }));
    r.envoi = { actif: !champ.disabled, valeur: champ.value, adresse: formulaire.getAttribute('action') };
    // 6. Place du logo changée : l'aperçu est redemandé avec elle ; zone vidée : le texte d'exemple revient
    choix.value = 'dessous'; choix.dispatchEvent(new Event('change'));
    await attendre(200);
    r.position = demandes[demandes.length - 1].position;
    zone.innerHTML = '<br>'; zone.dispatchEvent(new Event('input'));
    r.vide = { html: zone.innerHTML, exemple: getComputedStyle(zone, '::before').content.slice(0, 12) };
  } catch (e) { r.erreur = String(e && e.stack || e); }
  noter(r);
})();</script>"""

# Flèches « Précédent » et « Suivant » du navigateur : la règle qui désigne les pages de passage (script en tête de
# base.html), essayée sur des historiques types. Chaque page y est notée [adresse, clé] ; « soumis » : les clés des
# formulaires déjà enregistrés.
FLECHE_ESSAI = '<script>(function () {' + RELEVE + r"""
  var r = {};
  try {
    function pages(adresses) { return adresses.map(function (a, i) { return { adresse: a, cle: 'k' + i }; }); }
    function trajet(adresses, soumis, depart, sens) {          // les pages montrées en appuyant sur la flèche jusqu'au bout
      var p = pages(adresses), rang = depart, vues = [];
      for (var n = 0; n < 20; n++) {
        var arrivee = rang + sens;
        if (arrivee < 0 || arrivee >= p.length) { break; }
        if (FLECHE.passage(p, arrivee, soumis)) { var but = FLECHE.utile(p, arrivee, sens, soumis); if (but >= 0) { arrivee = but; } }
        rang = arrivee; vues.push(adresses[rang] + '@' + rang);
      }
      return vues;
    }
    var L = '/documents?type=facture', D = '/documents/3', E = '/documents/3/edit', N = '/documents/new?type=facture';
    r.outils = [typeof FLECHE.passage, typeof FLECHE.utile, typeof FLECHE.retour];
    r.modification = trajet(['/', L, D, E, D], ['k3'], 4, -1);                 // fiche modifiée puis enregistrée
    r.modificationAvance = trajet(['/', L, D, E, D], ['k3'], 0, 1);            // … et le même chemin par « Suivant »
    r.creation = trajet(['/', L, N, '/documents/9'], ['k2'], 3, -1);           // nouveau document enregistré
    r.suppression = trajet(['/', L, L, L], [], 3, -1);                         // fiche supprimée : son adresse ramène à la liste
    r.deuxFiches = trajet(['/', L, '/documents/1', L, '/documents/2', L], [], 5, -1);     // deux fiches ouvertes depuis la même liste
    r.actionSurLaFiche = trajet(['/', L, D, D, D], [], 4, -1);                 // deux actions enregistrées depuis la fiche
    r.formulaireQuitte = trajet(['/', L, N, '/clients'], [], 3, -1);           // formulaire quitté sans enregistrer : on y revient
    r.menuPuisRetour = trajet(['/', L, D, '/'], [], 3, -1);                    // tableau de bord par le menu : la flèche ramène à la fiche
    r.sansPageUtile = trajet([L, D, L], [], 2, -1);                            // rien d'utile plus loin : la page reste affichée
    r.scan = trajet(['/', '/documents?type=achat', '/scans/7/new', '/documents/9'], ['k2'], 3, -1);     // facture scannée vérifiée puis enregistrée
    r.autreFormulaire = [FLECHE.passage(pages(['/', '/parametres', '/x']), 1, ['k1']),      // une page qui n'est pas de saisie
                         FLECHE.passage(pages(['/', '/clients/4/edit', '/clients']), 1, ['k1']),
                         FLECHE.passage(pages(['/', '/clients/4/edit', '/clients']), 1, [])];
  } catch (e) { r.erreur = String(e && e.stack || e); }
  noter(r);
})();</script>"""

# La feuille telle que l'écran la montre, en millimètres : sa taille, le pied de page par rapport à son bord bas, la
# hauteur du corps (marge du haut, contenu, place du pied), le resserrement choisi par le script de la page (--serre),
# la hauteur d'une ligne du tableau, l'espace entre la fin du document et le pied, et ce que l'écran dit du nombre de pages.
FEUILLE = r"""
  function mesurerFeuille() {
    var d = document, mm = 96 / 25.4, f = d.querySelector('.page').getBoundingClientRect(), pied = d.querySelector('.pied').getBoundingClientRect();
    var a = function (v) { return Math.round(v / mm * 100) / 100; }, lignes = d.querySelectorAll('.lignes tbody tr');
    return { taille: [a(f.width), a(f.height)], piedSousLeBord: a(f.bottom - pied.bottom), piedHauteur: a(pied.height),
             corps: a(d.querySelector('.corps').getBoundingClientRect().height),
             serre: parseFloat(getComputedStyle(d.querySelector('.page')).getPropertyValue('--serre')),
             ligne: a(lignes[0].getBoundingClientRect().height), lignes: lignes.length,
             finAvantPied: a(pied.top - d.querySelector('.cloture').getBoundingClientRect().bottom),
             classes: d.documentElement.className, note: getComputedStyle(d.querySelector('.note-pages')).display };
  }
"""
FEUILLE_ESSAI = '<script>(function () {' + RELEVE + FEUILLE + ' setTimeout(function () { noter(mesurerFeuille()); }, 400); })();</script>'

# Facture imprimable : le logo seul dans l'en-tête, toujours à la même place (80 × 24 mm, à 17 mm du bord), et de même
# en bas de page (40 × 9 mm au plus, dans le coin droit) ; les plages sombres en olive.
IMPRESSION = '<script>(function () {' + RELEVE + FEUILLE + r"""
  setTimeout(function () {
    var d = document, img = d.querySelector('.marque img'), z = img.getBoundingClientRect(), mm = 96 / 25.4;
    var feuille = d.querySelector('.page').getBoundingClientRect(), s = getComputedStyle(img);
    var pied = d.querySelector('.pied .d'), bas = pied.querySelector('img'), zb = bas ? bas.getBoundingClientRect() : null;
    var vague = d.querySelector('.pied > svg').getBoundingClientRect();
    noter({ largeur: Math.round(z.width / mm), hauteur: Math.round(z.height / mm), gauche: Math.round((z.left - feuille.left) / mm),
            haut: Math.round((z.top - feuille.top) / mm), ajustement: s.objectFit, position: s.objectPosition,
            textes: d.querySelectorAll('.marque .nom, .marque .sous').length, image: [img.naturalWidth, img.naturalHeight],
            pied: pied.textContent.replace(/\s+/g, ' ').trim(),
            logoBas: zb ? { taille: [Math.round(zb.width / mm), Math.round(zb.height / mm)], droite: Math.round((feuille.right - zb.right) / mm),
                            sousLeBas: Math.round((vague.bottom - zb.bottom) / mm * 10) / 10, position: getComputedStyle(bas).objectPosition,
                            image: [bas.naturalWidth, bas.naturalHeight], adresseAGauche: pied.querySelector('.adr').getBoundingClientRect().right <= zb.left } : null,
            olive: [getComputedStyle(d.querySelector('.lignes thead tr:not(.esp) th')).backgroundColor,
                    getComputedStyle(d.querySelector('.totaux .net')).backgroundColor, getComputedStyle(d.querySelector('.titre')).color,
                    getComputedStyle(d.querySelector('.btn-print')).backgroundColor],
            vagues: [d.querySelector('.tete svg path:last-of-type').getAttribute('fill'), d.querySelector('.pied > svg path:last-of-type').getAttribute('fill')],
            identite: d.querySelector('.gauche .kv').textContent.replace(/\s+/g, ' ').trim().slice(0, 60), feuille: mesurerFeuille() });
  }, 400);
})();</script>"""

# Lecture des fichiers PNG : le navigateur sert d'arbitre. Il lit les fichiers d'essai fabriqués à la main (un par
# filtre de ligne), le fichier écrit par logo.py et un logo préparé par logo.py ; puis il écrit lui-même un PNG,
# que logo.py devra relire à l'identique.
import logo as preparation  # noqa: E402
from outils import motif, png_essai  # noqa: E402

PL, PH = 12, 10
_rvb = motif(PL * PH * 3, 7)
OPAQUE = b''.join(_rvb[3 * i:3 * i + 3] + b'\xff' for i in range(PL * PH))             # couleurs quelconques, toutes opaques
A_ECRIRE = bytes(PL * 4) + OPAQUE[PL * 4:]                                              # la même image, première ligne vide
_lignes = [OPAQUE[y * PL * 4:(y + 1) * PL * 4] for y in range(PH)]
FICHIERS_PNG = {f'filtre {f}': png_essai(PL, PH, 6, 8, _lignes, (f,)) for f in range(5)}
FICHIERS_PNG['filtres mêlés'] = png_essai(PL, PH, 6, 8, _lignes, (4, 0, 3, 1, 2))
FICHIERS_PNG['écrit par logo.py'] = preparation.ecrire_png(PL, PH, OPAQUE)
_marges = [bytes(24 * 4)] * 4 + [bytes(5 * 4) + bytes((30, 79, 163, 255)) * 9 + bytes(10 * 4)] * 3 + [bytes(24 * 4)] * 5   # 24 × 12
FICHIERS_PNG['préparé par logo.py'] = preparation.preparer(png_essai(24, 12, 6, 8, _marges, (1, 4)))['png']
PNG_ESSAI = '<script>(async function () {' + RELEVE + (r"""
  var r = { lus: {} }, fichiers = %s, couleurs = %s, L = %d, H = %d;
  function lire(adresse) {
    return new Promise(function (ok, echec) {
      var image = new Image();
      image.onload = function () {
        var c = document.createElement('canvas'); c.width = image.naturalWidth; c.height = image.naturalHeight;
        var g = c.getContext('2d'); g.drawImage(image, 0, 0);
        ok([c.width, c.height, Array.prototype.slice.call(g.getImageData(0, 0, c.width, c.height).data)]);
      };
      image.onerror = function () { echec(new Error('image refusée par le navigateur')); };
      image.src = adresse;
    });
  }
  try {
    for (var nom in fichiers) { r.lus[nom] = await lire(fichiers[nom]); }
    var c = document.createElement('canvas'); c.width = L; c.height = H;
    var g = c.getContext('2d'), image = g.createImageData(L, H);
    image.data.set(couleurs); g.putImageData(image, 0, 0);
    r.ecrit = c.toDataURL('image/png');
  } catch (e) { r.erreur = String(e && e.stack || e); }
  noter(r);
})();</script>""" % (json.dumps({nom: 'data:image/png;base64,' + base64.b64encode(f).decode() for nom, f in FICHIERS_PNG.items()}),
                     json.dumps(list(A_ECRIRE)), PL, PH))

# Facture scannée : le scan à côté du formulaire (ou au-dessus, sur téléphone), l'image qu'on agrandit dans son cadre,
# le fournisseur à créer qui se montre et se cache, le total lu sur le scan comparé au net calculé à chaque changement
SCAN_ESSAI = '<script>(function () {' + RELEVE + r"""
  var d = document, r = {};
  try {
    var vue = d.querySelector('.scan-vue').getBoundingClientRect(), saisie = d.getElementById('docForm').getBoundingClientRect();
    r.place = vue.right <= saisie.left + 1 ? 'a cote' : (vue.bottom <= saisie.top + 1 ? 'au-dessus' : 'autre');
    var cadre = d.getElementById('scanCadre'), image = cadre.querySelector('img'), plus = d.querySelector('[data-zoom="1"]'), moins = d.querySelector('[data-zoom="-1"]');
    r.imageDansLeCadre = Math.round(image.getBoundingClientRect().width) === cadre.clientWidth && image.naturalWidth === 1240;
    plus.click(); plus.click();
    r.agrandie = [image.style.width, cadre.scrollWidth > cadre.clientWidth + 1, d.documentElement.scrollWidth <= innerWidth];
    moins.click(); moins.click(); moins.click();
    r.reduite = [image.style.width, cadre.scrollWidth > cadre.clientWidth + 1];
    var liste = d.getElementById('clientSelect'), zone = d.getElementById('nouveauTiers'), nom = d.querySelector('[name="nouveau_nom"]');
    var change = function (valeur) { liste.value = valeur; liste.dispatchEvent(new Event('change', { bubbles: true })); return [zone.hidden, nom.required]; };
    r.nouveau = [liste.value, zone.hidden, nom.required, nom.value.slice(0, 27), d.querySelector('[name="nouveau_mf"]').value];
    r.connu = change(liste.options[1].value);
    r.denouveau = change('nouveau');
    var ecart = d.getElementById('lu-ecart'), prix = d.querySelector('[name="pu_0"]');
    r.compte = [d.getElementById('tot-net').textContent, d.getElementById('tot-lu').textContent.trim(), ecart.className, ecart.textContent];
    prix.value = '2451'; prix.dispatchEvent(new Event('input', { bubbles: true }));
    r.ecart = [d.getElementById('tot-net').textContent, ecart.className, ecart.textContent];
    r.colonnes = Array.prototype.map.call(d.querySelectorAll('#lignesTable thead th'), function (th) { return getComputedStyle(th).display === 'none' ? 0 : 1; }).join('');
    r.hors = releve().n; r.glisse = releve().glisse;
  } catch (e) { r.erreur = String(e && e.stack || e); }
  noter(r);
})();</script>"""

# nom de l'essai : (page, script ajouté à la fin, largeur et hauteur du cadre)
ESSAIS = {'menu': (pages['/'], MENU, 380, 560), 'ligne': (pages['/documents/new?type=facture'], LIGNE, 380, 560),
          'scan': (pages[f'/scans/{SCAN_LU}/new'], SCAN_ESSAI, 1280, 800), 'scan téléphone': (pages[f'/scans/{SCAN_LU}/new'], SCAN_ESSAI, 380, 700),
          'scanner une facture': (pages['/documents?type=achat'], FENETRE, 380, 560),
          'envoyer': (pages[f'/documents/{FA}'], FENETRE, 380, 560), 'mot de passe': (pages['/utilisateurs'], FENETRE, 380, 560),
          'modale': (pages['/exercices'], MODALE, 380, 560), 'logo': (pages['/parametres'], LOGO_ESSAI, 380, 560),
          'signature': (pages['/parametres'], SIGNATURE_ESSAI, 380, 560), 'signature large': (pages['/parametres'], SIGNATURE_ESSAI, 1100, 700),
          'fleche': (pages['/'], FLECHE_ESSAI, 380, 200),
          'imprime': (IMPRIME, IMPRESSION, 900, 700), 'feuille 12': (IMPRIME_12, FEUILLE_ESSAI, 900, 700),
          'feuille 40': (IMPRIME_40, FEUILLE_ESSAI, 900, 700), 'png': (pages['/compte'], PNG_ESSAI, 380, 200)}


# ═══ Une seule page, ouverte une seule fois par le navigateur ═══
class Lente(http.server.BaseHTTPRequestHandler):
    """Sert une image après quelques secondes : tant qu'elle n'est pas arrivée, le navigateur attend avant de
    rendre la page, ce qui laisse aux essais animés le temps de se dérouler en temps réel."""
    def do_GET(self):
        time.sleep(8)                 # de la marge : plus de cent cadres à rendre, et la machine peut être occupée
        self.send_response(200)
        self.send_header('Content-Type', 'image/gif')
        self.end_headers()
        self.wfile.write(b'GIF89a\x01\x00\x01\x00\x00\x00\x00;')

    def log_message(self, *a):
        pass


def cadre(nom, page, script, largeur, hauteur):
    source = page.replace('</body>', script + '</body>')
    return f'<iframe id="{html.escape(nom)}" style="width:{largeur}px;height:{hauteur}px;border:0" srcdoc="{html.escape(source)}"></iframe>\n'


serveur = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Lente)
threading.Thread(target=serveur.serve_forever, daemon=True).start()
corps = ['<!DOCTYPE html><html><head><meta charset="utf-8"></head><body><pre id="mesures"></pre>\n']
corps += [cadre(f'essai|{nom}', page, script, largeur, hauteur) for nom, (page, script, largeur, hauteur) in ESSAIS.items()]   # en premier : visibles à l'écran
corps += [cadre(f'{largeur}|{u}', pages[u], MESURE, largeur, 800) for largeur, urls in LARGEURS.items() for u in urls]
corps.append(f'<img src="http://127.0.0.1:{serveur.server_address[1]}/lente.gif" alt="" width="1" height="1"></body></html>')

exe = pdf.navigateur()
check('un navigateur est disponible (Chrome, Edge ou Chromium)', bool(exe), 'aucun : installez-en un, ou indiquez-le par CHROMIUM_BIN')
mesures, erreur = {}, ''
if exe:
    with tempfile.TemporaryDirectory(prefix='facturna-ecran-', ignore_cleanup_errors=True) as tmp:
        source = os.path.join(tmp, 'ecrans.html')
        with open(source, 'w', encoding='utf-8') as f:
            f.write(''.join(corps))
        commande = [exe, '--headless', '--disable-gpu', '--hide-scrollbars', '--disable-extensions', '--disable-background-networking',
                    '--disable-sync', '--no-first-run', '--no-default-browser-check', f'--user-data-dir={os.path.join(tmp, "profil")}',
                    '--window-size=1400,1000']
        if os.name != 'nt':
            commande += ['--no-sandbox', '--disable-dev-shm-usage']
        debut = time.time()
        try:
            p = subprocess.run(commande + ['--dump-dom', pathlib.Path(source).as_uri()], capture_output=True, timeout=180,
                               env=dict(os.environ, HOME=tmp, XDG_CONFIG_HOME=tmp, XDG_CACHE_HOME=tmp))
            m = re.search(r'<pre id="mesures">(.*?)</pre>', p.stdout.decode('utf-8', 'replace'), re.S)
            if m:
                mesures = dict(json.loads(ligne) for ligne in html.unescape(m.group(1)).strip().splitlines() if ligne.strip())
            erreur = p.stderr.decode('utf-8', 'replace')[-300:]
        except (subprocess.TimeoutExpired, OSError) as e:
            erreur = str(e)
        print(f'navigateur : {exe} — {len(mesures)} cadres mesurés en {time.time() - debut:.1f} s')
serveur.shutdown()
attendus = len(ESSAIS) + sum(len(u) for u in LARGEURS.values())
check(f'le navigateur a mesuré les {attendus} cadres', len(mesures) == attendus, (len(mesures), erreur))


def m(largeur, url):
    return mesures.get(f'{largeur}|{url}') or {}


# ═══ Téléphone : 320 px (petit modèle) et 380 px ═══
APPLI = SOCIETE + CONSOLE
LISTES = ['/documents?type=facture', '/documents?type=achat', '/clients', '/fournisseurs', '/articles', '/echeancier', '/journal',
          '/utilisateurs', '/plateforme', '/plateforme/operateurs', f'/documents/{FA}', '/documents/new?type=facture']
for largeur in (320, 380):
    faux = [(u, m(largeur, u).get('l')) for u in pages if m(largeur, u).get('l') != largeur]
    check(f'{largeur} px : chaque écran est bien affiché à cette largeur', faux == [], faux[:4])
    hors = [(u, m(largeur, u).get('page'), m(largeur, u).get('hors')) for u in pages
            if m(largeur, u).get('n') != 0 or not m(largeur, u).get('page') or m(largeur, u)['page'] > largeur]
    check(f"{largeur} px : rien ne dépasse de l'écran ni de sa carte, sur {len(pages)} écrans", hors == [], hors[:4])
    glisse = [(u, m(largeur, u).get('glisse')) for u in pages if m(largeur, u).get('glisse') != []]
    check(f'{largeur} px : aucun tableau à faire glisser de côté (seule la ligne des mois glisse)', glisse == [], glisse[:4])
    petits = [(u, m(largeur, u).get('petits')) for u in pages if m(largeur, u).get('petits') != []]
    check(f"{largeur} px : tous les champs font 16 px (pas d'agrandissement automatique sur iPhone)", petits == [], petits[:4])
    sans_barre = [(u, m(largeur, u).get('barre'), m(largeur, u).get('menu')) for u in APPLI
                  if m(largeur, u).get('barre') != 'flex' or (m(largeur, u).get('menu') or [''])[0] != 'hidden'
                  or m(largeur, u)['menu'][1] >= 0 or m(largeur, u)['menu'][2] != 'fixed']
    check(f"{largeur} px : barre du haut affichée, menu replié hors de l'écran", sans_barre == [], sans_barre[:4])
    tableaux = [(u, m(largeur, u).get('fiches'), m(largeur, u).get('ligne')) for u in LISTES
                if not m(largeur, u).get('fiches') or m(largeur, u).get('ligne') != 'grid']
    check(f'{largeur} px : les listes sont en fiches', tableaux == [], tableaux[:4])
    check(f'{largeur} px : liste des factures — les colonnes HT et TVA sont masquées (elles restent sur la fiche du document)',
          m(largeur, '/documents?type=facture').get('secondaires') == ['none'], m(largeur, '/documents?type=facture').get('secondaires'))

# ═══ Tablette (768 px) : même barre et même menu, mais les tableaux restent des tableaux ═══
hors = [(u, m(768, u).get('page'), m(768, u).get('hors')) for u in GRANDS if m(768, u).get('n') != 0 or not m(768, u).get('page') or m(768, u)['page'] > 768]
check("tablette : rien ne dépasse de l'écran", hors == [], hors[:4])
check('tablette : barre du haut et menu coulissant, tableaux conservés',
      all(m(768, u).get('barre') == 'flex' and (m(768, u).get('menu') or [''])[0] == 'hidden' for u in GRANDS if u != '/login')
      and all(m(768, u).get('ligne') == 'table-row' for u in ('/documents?type=facture', '/clients', '/utilisateurs')),
      [(u, m(768, u).get('barre'), m(768, u).get('ligne')) for u in GRANDS][:5])
check('tablette : la liste des factures tient sans glisser, colonnes HT et TVA masquées',
      m(768, '/documents?type=facture').get('glisse') == [] and m(768, '/documents?type=facture').get('secondaires') == ['none'],
      (m(768, '/documents?type=facture').get('glisse'), m(768, '/documents?type=facture').get('secondaires')))
print('   zones qui glissent sur tablette :', [(u, m(768, u).get('glisse')) for u in GRANDS if m(768, u).get('glisse')])

# ═══ Ordinateur (1280 px) : rien ne change — menu latéral fixe, pas de barre, tableaux ═══
hors = [(u, m(1280, u).get('page'), m(1280, u).get('hors')) for u in GRANDS if m(1280, u).get('n') != 0 or not m(1280, u).get('page') or m(1280, u)['page'] > 1280]
check("ordinateur : rien ne dépasse de l'écran", hors == [], hors[:4])
check('ordinateur : menu latéral visible et fixe, aucune barre de téléphone, tableaux en colonnes',
      all(m(1280, u).get('barre') == 'none' and m(1280, u).get('menu') == ['visible', 0, 'sticky'] for u in GRANDS if u != '/login')
      and all(m(1280, u).get('ligne') == 'table-row' for u in ('/documents?type=facture', '/clients', '/utilisateurs')),
      [(u, m(1280, u).get('barre'), m(1280, u).get('menu'), m(1280, u).get('ligne')) for u in GRANDS][:5])
check('ordinateur : la liste des factures garde toutes ses colonnes (HT et TVA comprises)',
      m(1280, '/documents?type=facture').get('secondaires') == ['table-cell'], m(1280, '/documents?type=facture').get('secondaires'))

# ═══ Essais animés, sur un écran de téléphone (380 × 560) ═══
e = mesures.get('essai|menu') or {}
cycles = e.get('cycles') or [{}, {}]
check("menu : le bouton l'ouvre en glissant, « Échap » puis un appui à côté le referment",
      len(cycles) == 2 and all(cy.get('ouvert') == ['visible', 0, 'true'] and (cy.get('ferme') or [0, 0])[1] < -250 for cy in cycles)
      and all(cy.get('depart', [0, 0])[1] < 0 for cy in cycles), e)
check("menu : fermé, il est retiré du clavier et des lecteurs d'écran, et le bouton l'annonce",
      all((cy.get('ferme') or ['', 0, ''])[0] == 'hidden' and cy['ferme'][2] == 'false' for cy in cycles)
      and (e.get('avant') or [''])[0] == 'hidden' and e.get('images', 0) > 5, e)

e = mesures.get('essai|ligne') or {}
check('saisie : une ligne ajoutée reçoit les mêmes libellés que la première (Qté, Prix HT, TVA…)',
      e.get('apres') == e.get('avant', 0) + 1 and e.get('libelles') == e.get('modele') and 'Qté' in (e.get('libelles') or [])
      and e.get('ligne') == 'grid', e)
check("saisie : la ligne ajoutée ne dépasse pas ; le bouton qui la retire dit ce qu'il fait",
      e.get('n') == 0 and e.get('page') == 380 and 'Retirer la ligne' in str(e.get('retirer')) and e.get('fin') == e.get('avant'), e)

for nom in ('envoyer', 'mot de passe', 'scanner une facture'):
    e = mesures.get(f'essai|{nom}') or {}
    z, ecran = e.get('zone') or [0, 0, 0, 0], e.get('ecran') or [0, 0]
    check(f"fenêtre « {nom} » : en bas de l'écran, entière, par-dessus la page",
          e.get('ouverte') is True and e.get('position') == 'fixed' and z[0] >= 0 and z[1] <= ecran[0] and z[2] >= 0
          and 0 < ecran[1] - z[3] <= 20 and e.get('hors') == 0, e)
    check(f'fenêtre « {nom} » : un appui dedans la laisse ouverte, un appui en dehors la referme',
          e.get('resteOuverte') is True and e.get('refermee') is True, e)

e = mesures.get('essai|modale') or {}
check("fenêtre « nouvel exercice » : plus haute que l'écran, elle part du haut et défile jusqu'à ses boutons",
      e.get('haut', -1) >= 0 and e.get('defile') == 'auto' and e.get('contenu', 0) >= e.get('bas', 0)
      and 0 < e.get('basApresDefilement', 0) <= e.get('ecran', 0) and e.get('gauche', -1) >= 0 and e.get('droite', 999) <= e.get('largeur', 0), e)

# ═══ Logo de la société : préparé à l'import, seul dans l'en-tête des documents ═══
CLAIR = [246, 241, 228, 255]            # blanc cassé dans lequel un logo foncé est repassé
e = mesures.get('essai|logo') or {}
check('logo : aucune erreur pendant les essais', e != {} and 'erreur' not in e, e.get('erreur', e))
x = e.get('marges') or {}
check('logo : les marges vides sont retirées (600 × 400 → 200 × 40, le dessin seul)',
      x.get('taille') == [200, 40] and x.get('origine') == [600, 400] and x.get('recadre') is True and x.get('transparent') is True, x)
check('logo : un logo foncé est reconnu, et repassé en clair seulement si on le demande',
      x.get('fonce') is True and x.get('clair') == [False, True] and x.get('couleurs') == [30, 79, 163, 255]
      and x.get('enClair') == CLAIR and x.get('tailleClair') == [200, 40], x)
x = e.get('clair') or {}
check('logo : un logo clair et bien cadré est gardé tel quel, sans proposition',
      x.get('taille') == [290, 94] and x.get('fonce') is False and x.get('recadre') is False and x.get('transparent') is True, x)
x = e.get('plein') or {}
check("logo : une image à fond plein est recadrée à son dessin, jamais repassée en clair",
      x.get('taille') == [100, 50] and x.get('transparent') is False and x.get('fonce') is False and x.get('clair') is False
      and x.get('couleurs') == [0, 0, 0, 255], x)
x = e.get('grande') or {}
check('logo : une très grande image est ramenée à 1200 px de côté', x.get('origine') == [1200, 240] and x.get('taille') == [1200, 240], x)
x = e.get('ecran') or {}
OLIVE = 'rgb(58, 64, 48)'               # #3A4030 : l'olive du logiciel, celui des documents
check("logo : le fichier choisi est montré sur fond olive, case « en clair » cochée d'office pour un logo foncé",
      x.get('visible') is True and x.get('coche') is True and 'Marges vides retirées' in x.get('info', '') and 'foncé' in x.get('conseil', '')
      and x.get('apercu') == 'data:image/png;base64,' and x.get('ligne') == 'flex' and x.get('fond') == OLIVE and e.get('hors') == 0, (x, e.get('hors')))
x = e.get('envoi') or {}
check("logo : c'est l'image préparée qui est envoyée (PNG recadré), à la bonne adresse, et annoncée comme telle",
      x.get('adresse') == '/upload-logo' and x.get('methode') == 'POST' and x.get('nom') == 'logo.png' and x.get('type') == 'image/png'
      and x.get('taille') == [200, 40] and x.get('prepare') == '1' and 'essai' in e.get('alerte', ''), (x, e.get('alerte')))
check("logo : avec lui part sa version pour les e-mails, aux couleurs d'origine (pas la version claire des documents)",
      x.get('courriel') == {'taille': [200, 40], 'couleur': [30, 79, 163, 255], 'nom': 'logo-courriel.png'}, x.get('courriel'))
x = e.get('courriel') or {}
check('logo des e-mails (navigateur) : un logo clair repassé en olive, une grande image ramenée à 400 × 120 au plus, un foncé gardé',
      x.get('clair') == [290, 94, [58, 64, 48, 255]] and x.get('grande') == [400, 80] and x.get('fonce') == [30, 79, 163, 255], x)
x = e.get('decoche') or {}
check('logo : case décochée, il part recadré dans ses couleurs',
      x.get('clair') is False and x.get('taille') == [200, 40] and x.get('couleurs') == [30, 79, 163, 255], x)
x = e.get('actuel') or {}
check("logo : le logo en place est montré sur l'olive de l'en-tête, avec le bouton pour le retirer",
      x.get('taille') == [220, 66] and x.get('fond') == OLIVE and x.get('retirer') is True, x)

# ═══ Facture scannée : le scan et le formulaire, sur ordinateur et sur téléphone ═══
for nom, place, colonnes in (('scan', 'a cote', '11101011'), ('scan téléphone', 'au-dessus', None)):
    e = mesures.get(f'essai|{nom}') or {}
    check(f'{nom} : le scan est {place.replace("a cote", "à côté")} du formulaire, son image tient dans son cadre, rien ne dépasse',
          'erreur' not in e and e.get('place') == place and e.get('imageDansLeCadre') is True and e.get('hors') == 0, e)
    check(f"{nom} : l'image s'agrandit dans son cadre (elle y défile) sans élargir la page, puis revient à sa taille",
          e.get('agrandie') == ['200%', True, True] and e.get('reduite') == ['100%', False], (e.get('agrandie'), e.get('reduite')))
    check(f'{nom} : fournisseur à créer proposé avec le nom et le matricule lus ; ses champs se cachent dès qu\'un fournisseur connu est choisi',
          e.get('nouveau') == ['nouveau', False, True, 'Établissements Ben Exemple ', '1357913N/A/C/000'] and e.get('connu') == [True, False]
          and e.get('denouveau') == [False, True], (e.get('nouveau'), e.get('connu'), e.get('denouveau')))
    check(f'{nom} : le total lu sur le scan est comparé au net calculé, à chaque changement',
          e.get('compte') == ['2622.500 TND', '2622.500 TND', 'bon', 'Identique au net à payer calculé.']
          and e.get('ecart') == ['2623.570 TND', 'ecart', 'Écart de 1.070 TND avec le net à payer calculé : vérifiez les lignes et le timbre.'], (e.get('compte'), e.get('ecart')))
    if colonnes:
        check(f'{nom} : à côté du scan, le tableau des lignes ne montre ni la remise ni le total hors taxes de chaque ligne', e.get('colonnes') == colonnes, e.get('colonnes'))
x = m(380, '/documents?type=achat')
check("liste des factures d'achat sur téléphone : les scans en attente tiennent dans l'écran", x.get('n') == 0 and x.get('page') == 380 and x.get('glisse') == [], x)

# ═══ Flèche « Précédent » du navigateur : formulaires enregistrés, fiches supprimées et pages déjà revues sont sautés ═══
e = mesures.get('essai|fleche') or {}
L_, D_ = '/documents?type=facture', '/documents/3'
check('flèche : la règle est en place sur les pages du logiciel, sans erreur', 'erreur' not in e and e.get('outils') == ['function'] * 3, e.get('erreur', e.get('outils')))
check('flèche : après une modification enregistrée, un clic ramène à la liste, un second au tableau de bord — de même par « Suivant »',
      e.get('modification') == [L_ + '@1', '/@0'] and e.get('modificationAvance') == [L_ + '@1', D_ + '@4'], (e.get('modification'), e.get('modificationAvance')))
check("flèche : après la création d'un document, le formulaire enregistré est sauté ; un formulaire quitté sans enregistrer ne l'est pas",
      e.get('creation') == [L_ + '@1', '/@0'] and e.get('formulaireQuitte') == ['/documents/new?type=facture@2', L_ + '@1', '/@0'],
      (e.get('creation'), e.get('formulaireQuitte')))
check("flèche : le formulaire d'une facture scannée, une fois enregistré, est sauté lui aussi", e.get('scan') == ['/documents?type=achat@1', '/@0'], e.get('scan'))
check("flèche : après une suppression, la fiche supprimée et les copies de la liste sont sautées ; s'il n'y a rien d'utile plus loin, la page reste",
      e.get('suppression') == ['/@0'] and e.get('sansPageUtile') == [D_ + '@1', L_ + '@0'], (e.get('suppression'), e.get('sansPageUtile')))
check('flèche : une page revue plusieurs fois (liste, fiche après chaque action) ne reparaît qu’une fois, à sa dernière visite',
      e.get('deuxFiches') == ['/documents/2@4', '/documents/1@2', '/@0'] and e.get('actionSurLaFiche') == [L_ + '@1', '/@0'],
      (e.get('deuxFiches'), e.get('actionSurLaFiche')))
check('flèche : elle ramène toujours à la page qu’on vient de quitter (tableau de bord ouvert par le menu → la fiche) ; seules les pages de saisie comptent comme formulaires',
      e.get('menuPuisRetour') == [D_ + '@2', L_ + '@1', '/@0'] and e.get('autreFormulaire') == [False, True, False],
      (e.get('menuPuisRetour'), e.get('autreFormulaire')))

# ═══ Signature des e-mails : zone de saisie mise en forme, logo à gauche du texte, collage direct ═══
for nom, largeur in (('signature large', 1100), ('signature', 380)):
    e = mesures.get(f'essai|{nom}') or {}
    ou = 'ordinateur' if largeur > 500 else 'téléphone'
    check(f'signature ({ou}) : aucune erreur pendant les essais', e != {} and 'erreur' not in e, e.get('erreur', e))
    x = e.get('zone') or {}
    check(f'signature ({ou}) : la zone de saisie montre la signature enregistrée avec sa mise en forme, comme dans un e-mail (Arial 14 px)',
          x.get('html') == SIGNATURE_ZONE and x.get('modifiable') is True and x.get('police', '').startswith('Arial') and x.get('taille') == '14px'
          and x.get('champ') == [True, 'email_signature_html'] and x.get('position') == 'gauche'
          and x.get('boutons') == ['G', 'I', 'S', 'Retirer la mise en forme'], x)
    x = e.get('apercu') or {}
    logo_, texte_, cadre_ = x.get('logo') or [0] * 4, x.get('texte') or [0] * 4, x.get('cadre') or [0] * 4
    check(f"signature ({ou}) : l'aperçu est le bloc des e-mails — le logo (170 × 34) à gauche du texte, à la même hauteur, sans les traits "
          "des tableaux du logiciel, rien ne dépasse",
          x.get('image') == [240, 48] and logo_[2] - logo_[0] == 170 and logo_[3] - logo_[1] == 34 and 0 < texte_[0] - logo_[2] <= 16
          and abs((logo_[1] + logo_[3]) - (texte_[1] + texte_[3])) <= 2 and texte_[2] <= cadre_[2] and logo_[0] >= cadre_[0]
          and x.get('bordure') == '0px' and x.get('tableau', 9999) <= cadre_[2] - cadre_[0] and x.get('sansErreur') is True
          and x.get('vide') is True and e.get('hors') == 0, (x, e.get('hors')))
    check(f"signature ({ou}) : dans l'aperçu, trois lignes, le nom en gras, l'adresse e-mail devenue un lien souligné",
          x.get('lignes') == 3 and x.get('gras') == '700' and x.get('lien') == ['mailto:commercial@exemple-distribution.tn', 'underline'], x)
    x = e.get('collage') or {}
    demande = x.get('demande') or {}
    check(f'signature ({ou}) : un collage part au serveur sans ses commentaires, styles ni images, et sa réponse entre dans la zone ; '
          "les images sont signalées, l'aperçu suit",
          demande.get('adresse') == '/parametres/signature' and demande.get('methode') == 'POST' and demande.get('position') == 'gauche'
          and '<b>Collé</b>' in demande.get('html', '') and not re.search(r'<style|StartFragment|data:image', demande.get('html', 'data:image'))
          and x.get('zone') == '<b>Collé</b><br>Deuxième ligne' and x.get('note') is True and x.get('demandes') == 2
          and x.get('suite') == '<b>Collé</b><br>Deuxième ligne' and x.get('apercu') == '<div>aperçu 2</div>', x)
    check(f'signature ({ou}) : serveur injoignable pendant un collage — le texte seul est repris ; image collée seule — rien ne change, '
          "et la page dit d'où vient le logo",
          e.get('panne') == 'Collé Deuxième ligne' and e.get('image') == {'zone': 'Texte en place', 'note': True, 'demandes': 2},
          (e.get('panne'), e.get('image')))
    check(f'signature ({ou}) : « G » met la sélection en gras ; « Retirer la mise en forme », sans sélection, porte sur toute la signature',
          e.get('gras') == '<b>Prénom Nom</b><div><i>Fonction</i></div>' and e.get('retire') == 'Prénom Nom<div>Fonction</div>',
          (e.get('gras'), e.get('retire')))
    check(f"signature ({ou}) : à l'envoi du formulaire, la signature le rejoint ; la place du logo changée, l'aperçu est redemandé ; "
          "zone vidée, le texte d'exemple revient",
          e.get('envoi') == {'actif': True, 'valeur': '<i>À enregistrer</i>', 'adresse': '/parametres/email'} and e.get('position') == 'dessous'
          and (e.get('vide') or {}).get('html') == '' and 'Prénom Nom' in (e.get('vide') or {}).get('exemple', ''), (e.get('envoi'), e.get('position'), e.get('vide')))

e = mesures.get('essai|imprime') or {}
check("document imprimé : le logo seul dans l'en-tête, sans le nom dessous, à sa place (80 × 24 mm à 17 mm du bord)",
      e.get('largeur') == 80 and e.get('hauteur') == 24 and e.get('gauche') == 17 and e.get('haut') == 9 and e.get('textes') == 0
      and e.get('ajustement') == 'contain' and e.get('position') == '0% 50%' and e.get('image') == [480, 96], e)
x = e.get('logoBas') or {}
check('document imprimé : en bas aussi le logo remplace le nom — coin droit, 40 × 9 mm au plus, adresse à sa gauche',
      x.get('taille') == [40, 9] and x.get('droite') == 17 and x.get('sousLeBas') == 3.5 and x.get('position') == '100% 100%'
      and x.get('image') == [480, 96] and x.get('adresseAGauche') is True
      and 'Société Tunisienne' not in e.get('pied', 'Société Tunisienne') and e.get('pied', '').startswith('12 rue du Lac'), (x, e.get('pied')))
check('document imprimé : le nom de la société reste écrit en toutes lettres (informations de paiement)',
      e.get('identite', '').startswith('Raison sociale') and 'Société Tunisienne de Distribution' in e.get('identite', ''), e.get('identite'))
check("document imprimé : l'olive du logiciel remplace le noir (titres du tableau, net à payer, titre, vagues, bouton)",
      e.get('olive') == [OLIVE] * 4 and e.get('vagues') == ['#3A4030', '#3A4030'], (e.get('olive'), e.get('vagues')))
# Feuille A4 : 210 × 297 mm exactement, le pied de page posé sur le bord bas
feu = e.get('feuille') or {}
check("feuille à l'écran : exactement 210 × 297 mm, pied de page de 28 mm posé sur son bord bas ; une facture courte garde sa mise en page normale",
      feu.get('taille') == [210, 297] and feu.get('piedSousLeBord') == 0 and feu.get('piedHauteur') == 28 and feu.get('serre') == 0
      and feu.get('classes') == 'une-page' and feu.get('note') == 'none' and feu.get('finAvantPied', 0) >= 3, feu)
f12 = mesures.get('essai|feuille 12') or {}
check("12 lignes : resserrées juste ce qu'il faut pour tenir sur une feuille de 210 × 297 mm, la fin du document à 3 mm au moins du pied de page",
      f12.get('taille') == [210, 297] and f12.get('piedSousLeBord') == 0 and f12.get('lignes') == 12 and 0 < f12.get('serre', 0) <= 1
      and 294 < f12.get('corps', 0) <= 296 and 6 < f12.get('ligne', 0) < 8.9 and f12.get('finAvantPied', 0) >= 3
      and f12.get('classes') == 'une-page' and f12.get('note') == 'none', f12)
f40 = mesures.get('essai|feuille 40') or {}
check("40 lignes : plusieurs feuilles — la mise en page reste normale, et l'écran le dit sous le bouton Imprimer",
      f40.get('lignes') == 40 and f40.get('serre') == 0 and f40.get('ligne', 0) >= 8.9 and f40.get('taille', [0, 0])[0] == 210
      and f40.get('taille', [0, 0])[1] > 400 and f40.get('piedSousLeBord') == 0 and f40.get('classes') == 'plusieurs-pages'
      and f40.get('note') == 'block', f40)
sans_noir = [f for f in ('document_pdf.html', 'certificat.html', 'parametres.html')
             if '#151413' in open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'templates', f), encoding='utf-8').read()]
check("documents : plus aucune trace de l'ancien noir dans les gabarits", sans_noir == [], sans_noir)

# ═══ Fichiers PNG : le navigateur et logo.py lisent et écrivent la même chose ═══
e = mesures.get('essai|png') or {}
lus = e.get('lus') or {}
faux = [nom for nom in FICHIERS_PNG if nom != 'préparé par logo.py' and lus.get(nom) != [PL, PH, list(OPAQUE)]]
check("PNG : le navigateur lit les fichiers d'essai comme prévu — un par filtre de ligne, et celui écrit par logo.py",
      'erreur' not in e and len(lus) == len(FICHIERS_PNG) and faux == [], (e.get('erreur'), faux))
check('PNG : un logo préparé par logo.py (recadré 24 × 12 → 9 × 3, passé en clair) est lu tel quel par le navigateur',
      lus.get('préparé par logo.py') == [9, 3, list(bytes(preparation.CLAIR) + b'\xff') * 27], lus.get('préparé par logo.py'))
ecrit = base64.b64decode((e.get('ecrit') or 'x,').split(',', 1)[1])
try:
    relu = preparation.lire_png(ecrit)
    filtres = sorted(set(zlib.decompress(b''.join(re.findall(rb'....IDAT(.*?)....(?=....IEND|....IDAT)', ecrit, re.S)))[0::PL * 4 + 1]))
except Exception as erreur:                               # noqa: BLE001
    relu, filtres = repr(erreur), None
check("PNG : logo.py relit à l'identique un fichier écrit par le navigateur", relu == (PL, PH, bytearray(A_ECRIRE)), relu if isinstance(relu, str) else relu[:2])
print('   filtres de ligne employés par le navigateur dans ce fichier :', filtres)

b.fin()
