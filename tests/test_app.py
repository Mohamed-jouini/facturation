"""Parcours de base : connexion, paramètres, tiers, factures, avoirs, achats, TVA, verrouillage."""
import io
import os
import re
import sys
from datetime import date

from outils import MDP, MDP_INITIAL, ORIGINE, Banc, connexion, doc_id, message, post, refusee

b = Banc()
A, check = b.A, b.check
from montant_lettres import montant_en_lettres as mel  # noqa: E402

ARABE = re.compile('[\u0600-\u06FF]')

A.init_db()          # 2e appel : doit être idempotent
c = A.app.test_client()

# ── Sécurité de base ──
r = c.get('/')
check('non connecté -> redirection login', r.status_code == 302 and '/login' in r.headers['Location'])
check('api non connecté -> 401', c.get('/api/clients').status_code == 401)
check('POST sans Origin -> 403', c.post('/login', data={'societe': 'test', 'username': 'admin', 'password': MDP_INITIAL}).status_code == 403)
check('POST origine étrangère -> 403', c.post('/login', data={}, headers={'Origin': 'http://evil.example'}).status_code == 403)
r = connexion(c, 'admin', 'faux')
check('mauvais mot de passe refusé : retour à la page de connexion, qui le dit', refusee(r) and 'incorrect' in message(c, r), (r.status_code, r.headers.get('Location')))
r = post(c, '/login', {'username': 'admin', 'password': MDP_INITIAL})
check('connexion sans code société refusée', refusee(r) and 'incorrect' in message(c, r))
r = connexion(c, 'admin', MDP_INITIAL, code='ailleurs')
t = message(c, r)
check('code société inconnu refusé, même message ; le code saisi est gardé dans le formulaire',
      refusee(r) and r.headers['Location'] == '/login?societe=ailleurs' and 'Code société, identifiant ou mot de passe incorrect' in t
      and 'name="societe" value="ailleurs"' in t, r.headers.get('Location'))
r = connexion(c, 'admin', 'faux', next='/clients')
check('connexion refusée : la page demandée au départ est gardée pour la connexion suivante',
      r.status_code == 303 and r.headers.get('Location') == '/login?societe=test&next=%2Fclients'
      and 'name="next" value="/clients"' in message(c, r), r.headers.get('Location'))
r = connexion(c, 'admin', MDP_INITIAL, code='TEST', next='//evil.example')
check('login OK (code en majuscules accepté) + next externe neutralisé', r.status_code == 302 and r.headers['Location'] == '/', r.headers.get('Location'))
check('code société retenu pour la prochaine connexion', 'facturna_societe=test' in r.headers.get('Set-Cookie', ''))
r = c.get('/login')
check('déjà connecté : la page de connexion (flèche « retour ») renvoie dans son espace', r.status_code == 302 and r.headers['Location'] == '/', r.status_code)
check('1re connexion : changement de mot de passe imposé', c.get('/').headers.get('Location') == '/compte')
r = post(c, '/compte/mot-de-passe', {'actuel': MDP_INITIAL, 'nouveau': MDP, 'confirmation': MDP})
check('mot de passe initial remplacé', r.headers.get('Location') == '/' and c.get('/').status_code == 200)
r = c.get('/healthz')
check('healthz : répond « ok » suivi de la version en service', r.status_code == 200 and r.text == f'ok {A.VERSION}' and A.VERSION == 'dev', r.text)

# ── Paramètres ──
post(c, '/parametres', {'raison_sociale': 'D-Technology', 'matricule_fiscal': '1234567A/A/M/000',
                        'timbre': '1.000', 'tva_rates': '0, 7,13,19', 'exercice_courant': '2026',
                        'prefix_facture': 'FA', 'prefix_devis': 'DEV', 'prefix_avoir': 'AV',
                        'num_format': '{prefix.__class__}'})
soc = b.one("SELECT * FROM societe")
check('paramètres enregistrés (TVA + exercice)', soc['tva_rates'] == '0,7,13,19' and soc['exercice_courant'] == '2026', soc)
check('format de numéro non listé rejeté', soc['num_format'] == '{prefix}-{year}-{num:04d}', soc['num_format'])
check('nouveaux préfixes par défaut', (soc['prefix_commande'], soc['prefix_livraison'], soc['prefix_commande_achat']) == ('BC', 'BL', 'BCF'))

# ── Exercice ──
post(c, '/exercices/new', {'annee': '2026', 'libelle': "L'exercice 2026", 'debut_num': '87', 'actif': 'on'})
check('exercice créé', b.one("SELECT debut_num, actif FROM exercices WHERE annee='2026'") == {'debut_num': 87, 'actif': True})
r = c.get('/exercices'); check('page exercices', r.status_code == 200 and 'openEdit(' in r.text, r.status_code)
eid = b.one("SELECT id FROM exercices")['id']
post(c, f'/exercices/{eid}/edit', {'libelle': 'Ex 2026', 'debut_num': '87', 'date_debut': '', 'date_fin': ''})
check('exercice modifié (dates vides)', b.one("SELECT libelle, date_debut FROM exercices") == {'libelle': 'Ex 2026', 'date_debut': None})

# ── Tiers ──
post(c, '/clients/new', {'raison_sociale': "Client O'Test <b>", 'matricule_fiscal': '111'})
post(c, '/fournisseurs/new', {'raison_sociale': 'Fournisseur SA', 'matricule_fiscal': '222'})
c.get('/')                                   # affiche les messages en attente
cid = b.one("SELECT id FROM tiers WHERE type='client'")['id']
fid = b.one("SELECT id FROM tiers WHERE type='fournisseur'")['id']
check('client + fournisseur créés', cid and fid)
r = c.get('/clients'); check('liste clients (échappement HTML)', r.status_code == 200 and '&lt;b&gt;' in r.text and 'Fournisseur SA' not in r.text)
r = c.get('/fournisseurs'); check('liste fournisseurs', r.status_code == 200 and 'Fournisseur SA' in r.text)
check('form édition tiers', c.get(f'/clients/{cid}/edit').status_code == 200)
check('client via /fournisseurs -> 404', c.get(f'/fournisseurs/{cid}/edit').status_code == 404)
r = post(c, '/clients/new', {'raison_sociale': 'Mauvais mail', 'email': 'pas-une-adresse'})
check('e-mail de tiers invalide refusé', b.one("SELECT COUNT(*) n FROM tiers")['n'] == 2)

# ── Facture de vente ──
for t in A.DOC_TYPES:
    r = c.get(f'/documents/new?type={t}')
    check(f'formulaire nouveau {t}', r.status_code == 200, r.status_code)
check('numéro proposé FA-2026-0087', 'FA-2026-0087' in c.get('/documents/new?type=facture').text)
lignes = {'desc_0': 'Prestation A', 'qte_0': '2', 'pu_0': '100.000', 'tva_0': '19', 'remise_0': '0',
          'desc_1': 'Article B', 'qte_1': '1', 'pu_1': '50,500', 'tva_1': '7', 'remise_1': '10',
          'desc_25': 'Ligne 26 (au-delà de 20)', 'qte_25': '1', 'pu_25': '10', 'tva_25': '0', 'remise_25': '0'}
r = post(c, '/documents/new', dict(lignes, type='facture', client_id=cid, exercice='2026',
                                   date_doc='2026-03-15', date_echeance='', avec_timbre='on',
                                   notes='Test', numero='PIRATE'))
fa = doc_id(r)
d = b.doc(fa)
check('facture numérotée FA-2026-0087', d['numero'] == 'FA-2026-0087', d['numero'])
check('totaux facture', (round(d['total_ht'], 3), round(d['total_tva'], 3), round(d['total_net'], 3)) == (255.45, 41.182, 297.632),
      (d['total_ht'], d['total_tva'], d['total_net']))
check('3 lignes dont index 25', b.one("SELECT COUNT(*) n FROM lignes WHERE document_id=%s", (fa,))['n'] == 3)
check('échéance par défaut : date + 30 jours', d['echeance_eff'] == date(2026, 4, 14) and d['date_echeance'] is None, d['echeance_eff'])
r = c.get(f'/documents/{fa}'); check('fiche facture', r.status_code == 200 and '297.632' in r.text and 'Règlements' in r.text, r.status_code)
check('lettres sur la fiche', 'Deux cent quatre-vingt-dix-sept dinars et six cent trente-deux millimes' in r.text)
r = c.get(f'/documents/{fa}/pdf'); check('page imprimable facture', r.status_code == 200 and 'FA-2026-0087' in r.text and 'TVA 19%' in r.text, r.status_code)
check('échéance imprimée sur la facture', '14/04/2026' in r.text)
r = c.get(f'/documents/{fa}/edit'); check('formulaire édition (GET)', r.status_code == 200 and 'Prestation A' in r.text, r.status_code)
check('édition : le client reste sélectionné', re.search(r'<option value="%d"[^>]*selected' % cid, r.text) is not None)

# édition (plantait dans la version d'origine : variable f non définie)
r = post(c, f'/documents/{fa}/edit', dict(lignes, type='facture', client_id=cid, exercice='2026',
                                          date_doc='2026-03-16', avec_timbre='on',
                                          langue='ar', ar_mahkama='x', ar_mahkama_show='1',
                                          numero='PIRATE'))
d = b.one("SELECT numero, statut, langue, date_doc FROM documents WHERE id=%s", (fa,))
check('édition POST OK, numéro inchangé', r.status_code == 302 and d['numero'] == 'FA-2026-0087' and str(d['date_doc']) == '2026-03-16', d)
check('français seulement : la langue arabe demandée est ignorée', d['langue'] == 'fr', d['langue'])
r = c.get(f'/documents/{fa}/pdf')
check("français seulement : la facture s'imprime en français", r.status_code == 200 and 'Facturé à' in r.text and 'Net à payer' in r.text and not ARABE.search(r.text), r.status_code)
check("français seulement : plus d'impression en arabe", c.get(f'/documents/{fa}/pdf/ar').status_code == 404)
check('français seulement : aucun choix de langue à la saisie', 'name="langue"' not in c.get(f'/documents/{fa}/edit').text
      and 'name="langue"' not in c.get('/documents/new?type=facture').text)
post(c, f'/documents/{fa}/reglements', {'montant': '297.632', 'mode': 'virement', 'date_reglement': '2026-03-20'})
check('facture payée par un règlement', b.one("SELECT statut FROM documents WHERE id=%s", (fa,))['statut'] == 'paye')

# 2e facture : numéro suivant
r = post(c, '/documents/new', {'type': 'facture', 'client_id': cid, 'exercice': '2026', 'date_doc': '2026-03-20',
                               'desc_0': 'X', 'qte_0': '1', 'pu_0': '1000', 'tva_0': '19'})
fa2 = doc_id(r)
check('2e facture FA-2026-0088', b.one("SELECT numero FROM documents WHERE id=%s", (fa2,))['numero'] == 'FA-2026-0088')

# ── Devis -> facture ; avoir ──
r = post(c, '/documents/new', {'type': 'devis', 'client_id': '', 'exercice': '2026', 'date_doc': '2026-03-01',
                               'desc_0': 'Devis', 'qte_0': '3', 'pu_0': '10', 'tva_0': '13'})
dv = doc_id(r)
check('devis DEV-2026-0087', b.one("SELECT numero FROM documents WHERE id=%s", (dv,))['numero'] == 'DEV-2026-0087')
r = post(c, f'/documents/{dv}/transformer/facture'); fa3 = doc_id(r)
d3 = b.doc(fa3)
check('devis converti en FA-2026-0089', d3['numero'] == 'FA-2026-0089' and d3['origine_id'] == dv and round(d3['total_ttc'], 3) == 33.9, d3['numero'])
check('la facture issue du devis porte le timbre', d3['timbre'] == 1.0)
check('devis marqué traité', 'Traité' in c.get(f'/documents/{dv}').text)
check('transformation interdite -> 400', post(c, f'/documents/{fa3}/transformer/facture').status_code == 400
      and post(c, f'/documents/{fa3}/transformer/livraison').status_code == 400)
post(c, f'/documents/{fa3}/annuler', {'annuler': '1'})
check('facture annulée', b.one("SELECT statut FROM documents WHERE id=%s", (fa3,))['statut'] == 'annule')
r = post(c, f'/documents/{fa2}/transformer/avoir'); av = doc_id(r)
d = b.doc(av)
check('avoir AV-2026-0087 = 1190', d['numero'] == 'AV-2026-0087' and d['type'] == 'avoir' and round(d['total_ttc'], 3) == 1190.0, d['numero'])
check("l'avoir total solde la facture", b.doc(fa2)['statut'] == 'paye' and abs(b.doc(fa2)['reste']) < 0.001)
check('fiche avoir + page imprimable', c.get(f'/documents/{av}').status_code == 200 and c.get(f'/documents/{av}/pdf').status_code == 200)
# avoir partiel : on réduit à 400 HT
post(c, f'/documents/{av}/edit', {'type': 'avoir', 'client_id': cid, 'exercice': '2026', 'date_doc': '2026-03-25',
                                  'desc_0': 'Retour partiel', 'qte_0': '1', 'pu_0': '400', 'tva_0': '19'})
d2 = b.doc(fa2)
check('avoir partiel : la facture redevient due pour 714', d2['statut'] == 'en_cours' and round(d2['reste'], 3) == 714.0, (d2['statut'], d2['reste']))

# ── Achats ──
r = post(c, '/documents/new', {'type': 'achat', 'client_id': fid, 'exercice': '2026', 'date_doc': '2026-03-10', 'numero': ''})
check('achat sans numéro refusé', '/documents/new?type=achat' in r.headers['Location'])
r = post(c, '/documents/new', {'type': 'achat', 'client_id': cid, 'exercice': '2026', 'date_doc': '2026-03-10',
                               'numero': 'F-778/2026',
                               'desc_0': 'Matériel', 'qte_0': '4', 'pu_0': '250', 'tva_0': '19',
                               'desc_1': 'Livre', 'qte_1': '2', 'pu_1': '30', 'tva_1': '0'})
ac = doc_id(r)
d = b.doc(ac)
check('achat enregistré, client refusé comme fournisseur', d['numero'] == 'F-778/2026' and d['tiers_id'] is None and round(d['total_tva'], 3) == 190.0, d['numero'])
post(c, f'/documents/{ac}/edit', {'type': 'achat', 'client_id': fid, 'exercice': '2026', 'date_doc': '2026-03-10',
                                  'numero': 'F-778/2026',
                                  'desc_0': 'Matériel', 'qte_0': '4', 'pu_0': '250', 'tva_0': '19',
                                  'desc_1': 'Livre', 'qte_1': '2', 'pu_1': '30', 'tva_1': '0'})
check('achat rattaché au fournisseur', b.one("SELECT tiers_id FROM documents WHERE id=%s", (ac,))['tiers_id'] == fid)
check('fiche achat', 'Fournisseur SA' in c.get(f'/documents/{ac}').text)
check('pas de page imprimable pour un achat', c.get(f'/documents/{ac}/pdf').status_code == 404 and c.get(f'/documents/{ac}/fichier.pdf').status_code == 404)
r = post(c, f'/documents/{ac}/transformer/avoir_achat'); ava = doc_id(r)
check('avoir fournisseur', b.one("SELECT type, numero FROM documents WHERE id=%s", (ava,)) == {'type': 'avoir_achat', 'numero': 'AV-F-778/2026'})
post(c, f'/documents/{ava}/edit', {'type': 'avoir_achat', 'client_id': fid, 'exercice': '2026', 'date_doc': '2026-03-28',
                                   'numero': 'AVF-12', 'desc_0': 'Retour', 'qte_0': '1', 'pu_0': '250', 'tva_0': '19'})
r = post(c, '/documents/new', {'type': 'achat', 'client_id': fid, 'exercice': '2026', 'date_doc': '2026-03-11', 'numero': 'F-778/2026',
                               'desc_0': 'Doublon', 'qte_0': '1', 'pu_0': '0', 'tva_0': '19'})
doublon = doc_id(r)
check("facture d'achat en double signalée", 'porte déjà le numéro' in c.get(r.headers['Location']).text)
post(c, f'/documents/{doublon}/delete')

# ── Listes ──
for t in A.DOC_TYPES:
    r = c.get(f'/documents?type={t}')
    check(f'liste {t}', r.status_code == 200, r.status_code)
check('type inconnu -> 404', c.get('/documents?type=xxx').status_code == 404)
r = c.get('/documents?type=facture&statut=paye&date_debut=2026-03-01&date_fin=2026-03-31&client_id=%d' % cid)
check('liste filtrée (payées)', r.status_code == 200 and 'FA-2026-0087' in r.text and 'FA-2026-0088' not in r.text)
r = c.get('/documents?type=facture&statut=en_cours')
check('liste filtrée (non soldées)', 'FA-2026-0088' in r.text and 'FA-2026-0087' not in r.text and 'FA-2026-0089' not in r.text)

# ── TVA ──
# Ventes mars : FA87 (200@19 + 45.45@7 + 10@0), FA88 (1000@19), FA89 annulée, AV (-400@19)
#   base 19% = 200+1000-400 = 800 -> TVA 152 ; 7% : 45.45 -> 3.182 ; 0% : 10
# Achats : 1000@19 -> 190, 60@0 ; avoir -250@19 -> -47.5  => déductible 142.5
with A.app.test_request_context('/tva'):
    try:
        A.synthese(date(2026, 3, 1), date(2026, 3, 31))
        hors_espace = 'aucune erreur'
    except Exception as e:
        hors_espace = type(e).__name__
    A._close(None)
check("hors de l'espace d'une société, aucune de ses tables n'est visible", hors_espace == 'UndefinedTable', hors_espace)
syn = b.contexte(A.synthese, date(2026, 3, 1), date(2026, 3, 31))
check('TVA collectée 155.182', syn['vente']['tva'] == 155.182 and syn['vente']['ht'] == 855.45, syn['vente'])
check('TVA déductible 142.500', syn['achat']['tva'] == 142.5 and syn['achat']['ht'] == 810.0, syn['achat'])
check('TVA à payer 12.682', syn['solde'] == 12.682, syn['solde'])
r = c.get('/tva?du=2026-03-01&au=2026-03-31')
check('page TVA', r.status_code == 200 and '12.682' in r.text and 'TVA à payer' in r.text and 'FA-2026-0089' not in r.text, r.status_code)
check('timbre sur page TVA', '1.000 TND' in r.text)
check('page TVA défaut + période vide', c.get('/tva').status_code == 200 and 'Aucune vente' in c.get('/tva?du=2020-01-01&au=2020-01-31').text)
r = c.get('/'); check('tableau de bord', r.status_code == 200 and '855.450' in r.text and '12.682' in r.text, r.status_code)

# ── Verrouillage / suppressions ──
post(c, f'/documents/{fa}/verrouiller', {'verrouille': '1'})
r = c.get(f'/documents/{fa}/edit'); check('édition bloquée si verrouillé', r.status_code == 302)
post(c, f'/documents/{fa}/delete'); check('suppression bloquée si verrouillé', b.one("SELECT 1 x FROM documents WHERE id=%s", (fa,)) is not None)
post(c, f'/clients/{cid}/delete'); check('client avec documents non supprimable', b.one("SELECT 1 x FROM tiers WHERE id=%s", (cid,)) is not None)
post(c, f'/exercices/{eid}/delete'); check('exercice avec documents non supprimable', b.one("SELECT 1 x FROM exercices WHERE id=%s", (eid,)) is not None)
post(c, f'/documents/{dv}/delete'); check('devis supprimé, facture issue conservée', b.one("SELECT origine_id FROM documents WHERE id=%s", (fa3,)) == {'origine_id': None})
# Retour sur une fiche supprimée (flèche « Précédent » du navigateur, onglet resté ouvert) : retour à sa liste
r = c.get(f'/documents/{dv}')
t = message(c, r)
check("fiche supprimée revisitée : retour à la liste où elle figurait, avec un mot d'explication — plus de page d'erreur",
      r.status_code == 302 and r.headers['Location'] == '/documents?type=devis' and 'Not Found' not in t
      and re.search(r'<div class="flash warning">Devis \S+ : cette fiche a été supprimée\. Vous voici de retour à la liste\.</div>', t) is not None,
      (r.status_code, r.headers.get('Location'), re.findall(r'<div class="flash[^>]*>[^<]*', t)))
retours = [c.get(f'/documents/{dv}{suite}') for suite in ('/edit', '/pdf', '/fichier.pdf')]
check('… de même pour sa page de modification, sa page imprimable et son PDF',
      [r.headers.get('Location') for r in retours] == ['/documents?type=devis'] * 3)
message(c, retours[-1])                  # la liste s'affiche, comme dans un navigateur : les messages en attente sont lus
n_journal = b.one("SELECT COUNT(*) n FROM journal")['n']
message(c, c.get(f'/documents/{dv}'))    # une simple visite de la fiche supprimée…
r = post(c, f'/documents/{dv}/delete')   # … puis une action tentée sur elle
derniere = b.one("SELECT action, detail FROM journal ORDER BY id DESC LIMIT 1")
check('action tentée sur une fiche déjà supprimée : refusée avec la même explication, seule inscrite au journal (une simple visite ne l\'est pas)',
      r.headers.get('Location') == '/documents?type=devis' and 'cette fiche a déjà été supprimée.</div>' in message(c, r)
      and b.one("SELECT COUNT(*) n FROM journal")['n'] == n_journal + 1 and derniere['action'] == 'Refus'
      and 'déjà été supprimée' in derniere['detail'], derniere)
r = c.get('/documents/99999')
check('document inexistant -> 404, sur une page du logiciel, en français, avec le menu (plus la page brute du serveur)',
      r.status_code == 404 and '<title>Page introuvable' in r.text and "Cette page n'existe pas, ou n'existe plus." in r.text.replace('&#39;', "'")
      and 'Not Found' not in r.text and 'class="side"' in r.text and 'href="/">Tableau de bord</a>' in r.text, r.text[:300])
autre = b.client('admin', MDP)
check("fiche supprimée par quelqu'un d'autre : page « introuvable » (la mémoire des suppressions est celle de chaque session)",
      autre.get(f'/documents/{dv}').status_code == 404 and '<title>Page introuvable' in autre.get(f'/documents/{dv}').text)
r = c.get(f'/fournisseurs/{cid}/edit')
check('adresse sans page, côté tiers : la page propose la liste la plus proche', r.status_code == 404 and 'href="/fournisseurs">← Fournisseurs</a>' in r.text)
# Flèche « Précédent » du navigateur : la règle des pages de passage est en tête de chaque page du logiciel
t = c.get('/').text
check('flèche du navigateur : la règle est en tête de page (avant tout affichage), et une page ressortie de la mémoire du navigateur la prévient',
      t.index('window.FLECHE = {') < t.index('<style>') < t.index('<body') and 'window.FLECHE.retour(); } window.location.reload();' in t
      and 'window.FLECHE' in c.get(f'/documents/{fa}').text and 'window.FLECHE' not in A.app.test_client().get('/login').text)
check('fichier absent, appel de données inconnu, visiteur non connecté : réponses ordinaires, sans page du logiciel',
      c.get('/static/absent.png').status_code == 404 and 'Page introuvable' not in c.get('/static/absent.png').text
      and c.get('/api/inconnu').status_code == 404 and 'Page introuvable' not in c.get('/api/inconnu').text
      and A.app.test_client().get('/documents/99999').status_code == 302)
check('api next-numero', c.get('/api/next-numero?type=facture&exercice=2026').json == {'numero': 'FA-2026-0090'})
check('api clients', c.get('/api/clients').json[0]['id'] == cid)

# ── Logo ──
r = post(c, '/upload-logo', {'logo_file': (io.BytesIO(b'<svg/>'), 'x.svg')}, content_type='multipart/form-data')
check('logo SVG refusé', r.status_code == 400)
r = post(c, '/upload-logo', {'logo_file': (io.BytesIO(b'<script>alert(1)</script>'), 'faux.png')}, content_type='multipart/form-data')
check('faux PNG (contenu non image) refusé', r.status_code == 400)
r = post(c, '/upload-logo', {'logo_file': (io.BytesIO(b'%PDF-1.4 pas une image'), 'logo.png')}, content_type='multipart/form-data')
check('PDF refusé comme logo', r.status_code == 400)
r = post(c, '/upload-logo', {'logo_file': (io.BytesIO(b'\x89PNG\r\n\x1a\n' + b'0' * 32), 'mon logo.PNG')}, content_type='multipart/form-data')
check('logo PNG accepté et servi', r.status_code == 200 and c.get(r.json['url']).status_code == 200, r.text)
check('page paramètres', c.get('/parametres').status_code == 200)

# ── En-tête des documents : le logo ou le nom de la société, jamais les deux ──
def entete(page):
    return page[page.index('<div class="marque">'):page.index('<div class="titre">')]

def pied(page):
    return page[page.index('<div class="pied">'):]

def adresse_du_logo():
    return b.one("SELECT logo_url u FROM societe")['u']

def envoyer_logo(octets, nom='logo.png', **champs):
    return post(c, '/upload-logo', dict({'logo_file': (io.BytesIO(octets), nom)}, **champs), content_type='multipart/form-data')

# Le fichier ci-dessus a l'en-tête d'un PNG mais n'en est pas un : le logiciel ne peut pas le préparer (le recadrer).
# Il est affiché en haut tel quel ; en bas de page, où il serait illisible, le nom de la société reste à sa place.
imprime = c.get(f'/documents/{fa}/pdf').text
check("document imprimé : avec un logo, l'en-tête montre le logo seul, sans répéter le nom dessous",
      '<img src="/logo/logo.png?v=' in entete(imprime) and 'class="nom"' not in entete(imprime) and 'class="sous"' not in imprime
      and entete(imprime).count('D-Technology') == 1,          # une seule fois : le texte de remplacement de l'image
      entete(imprime))
check('logo non préparé : adresse sans la marque « p », et en bas de page le nom de la société reste écrit',
      re.fullmatch(r'/logo/logo\.png\?v=\d+', adresse_du_logo()) is not None
      and '<div>D-Technology</div>' in pied(imprime) and '<img' not in pied(imprime), adresse_du_logo())
check('document imprimé : le nom de la société figure toujours dans les informations de paiement',
      '<span>Raison sociale</span><span>D-Technology</span>' in imprime)
p = c.get('/parametres').text
check("paramètres : logo actuel montré sur fond olive, bouton pour le retirer, aperçu et passage en clair à l'import",
      '<div class="apercu-logo"><img src="/logo/logo.png?v=' in p and 'onclick="retirerLogo(this.form)"' in p
      and 'id="logoEssai" hidden' in p and 'id="logoClair"' in p and 'async function preparerLogo(' in p and 'background:#3A4030' in p)
check("paramètres : un logo que le logiciel n'a pas pu recadrer est signalé", "n'a pas pu être recadré automatiquement" in p)

# Un vrai PNG, envoyé sans préparation : petit dessin bleu foncé au milieu d'une grande image transparente
import logo as preparation      # noqa: E402
from outils import png_essai    # noqa: E402
BLEU = bytes((30, 79, 163, 255))
marges = png_essai(60, 40, 6, 8, [bytes(240)] * 12 + [bytes(60) + BLEU * 20 + bytes(100)] * 8 + [bytes(240)] * 20, (1, 4, 2))
r = envoyer_logo(marges, 'Logo société.PNG')
dossier = A.dossier_logos('test')
sur_disque = open(os.path.join(dossier, 'logo.png'), 'rb').read()
check('logo envoyé brut : le logiciel le prépare lui-même — recadré (60 × 40 → 20 × 8) et passé en clair',
      r.status_code == 200 and re.fullmatch(r'/logo/logo\.png\?v=\d+p', r.json['url']) is not None and adresse_du_logo() == r.json['url']
      and preparation.lire_png(sur_disque) == (20, 8, bytearray((bytes(preparation.CLAIR) + b'\xff') * 160)), r.text)
check("logo envoyé brut : l'image d'origine est gardée à côté, hors d'atteinte du site",
      open(os.path.join(dossier, 'logo-origine.png'), 'rb').read() == marges and c.get('/logo/logo-origine.png').status_code == 404
      and c.get(r.json['url']).data == sur_disque)
imprime = c.get(f'/documents/{fa}/pdf').text
check('logo préparé : il remplace le nom en bas de page comme en haut',
      '<img src="/logo/logo.png?v=' in entete(imprime) and '<div class="d logo">' in pied(imprime) and '<img src="/logo/logo.png?v=' in pied(imprime)
      and 'D-Technology</div>' not in pied(imprime) and imprime.count('<img src="/logo/logo.png?v=') == 2, pied(imprime)[-400:])
check("paramètres : un logo préparé n'est plus signalé", "n'a pas pu être recadré automatiquement" not in c.get('/parametres').text)
r = envoyer_logo(marges, prepare='1')
check("logo déjà préparé par la page Paramètres : enregistré tel quel, sans y toucher",
      re.fullmatch(r'/logo/logo\.png\?v=\d+p', r.json['url']) is not None and open(os.path.join(dossier, 'logo.png'), 'rb').read() == marges)
r = envoyer_logo(b'\xff\xd8\xff\xe0' + bytes(40), 'photo.jpg')
check("logo dans un autre format que PNG : accepté, mais non préparé (le nom reste en bas de page)",
      r.status_code == 200 and re.fullmatch(r'/logo/logo\.jpg\?v=\d+', r.json['url']) is not None
      and '<div>D-Technology</div>' in pied(c.get(f'/documents/{fa}/pdf').text))

# Un logo importé avant cette préparation (adresse sans « p ») est repris une fois, au démarrage du logiciel
open(os.path.join(dossier, 'logo.png'), 'wb').write(marges)
b.sql("UPDATE societe SET logo_url = '/logo/logo.png?v=1700000000'")
A.init_db()
check('démarrage : un ancien logo est préparé une fois (recadré, passé en clair, adresse marquée « p »)',
      re.fullmatch(r'/logo/logo\.png\?v=\d+p', adresse_du_logo()) is not None and adresse_du_logo() != '/logo/logo.png?v=1700000000p'
      and preparation.lire_png(open(os.path.join(dossier, 'logo.png'), 'rb').read())[:2] == (20, 8), adresse_du_logo())
avant = (adresse_du_logo(), open(os.path.join(dossier, 'logo.png'), 'rb').read())
A.init_db()
check("démarrage : un logo déjà prêt n'est plus touché", avant == (adresse_du_logo(), open(os.path.join(dossier, 'logo.png'), 'rb').read()))
open(os.path.join(dossier, 'logo.png'), 'wb').write(b'\x89PNG\r\n\x1a\n' + b'0' * 32)
b.sql("UPDATE societe SET logo_url = '/logo/logo.png?v=1700000000'")
A.init_db()
check('démarrage : un logo illisible est laissé tel quel, sans empêcher le démarrage', adresse_du_logo() == '/logo/logo.png?v=1700000000')

# Enregistrer les paramètres garde l'adresse du logo, marque comprise ; « Retirer le logo » la vide
champs = {'raison_sociale': 'D-Technology', 'matricule_fiscal': '1234567A/A/M/000', 'timbre': '1.000', 'tva_rates': '0,7,13,19',
          'exercice_courant': '2026', 'prefix_facture': 'FA', 'prefix_devis': 'DEV', 'prefix_avoir': 'AV'}
post(c, '/parametres', dict(champs, logo_url='/logo/logo.png?v=1797902650p'))
check('paramètres : adresse d\'un logo préparé conservée à l\'enregistrement', adresse_du_logo() == '/logo/logo.png?v=1797902650p')
post(c, '/parametres', dict(champs, logo_url='/logo/logo.png?v=1797902650pp'))
check('paramètres : adresse de logo mal formée refusée', adresse_du_logo() == '')
post(c, '/parametres', dict(champs, logo_url=''))    # ce que fait « Retirer le logo » : l'adresse vidée, puis enregistrée
imprime = c.get(f'/documents/{fa}/pdf').text
check("document imprimé : sans logo, le nom de la société en haut et en bas",
      '<div class="nom">D-Technology</div>' in entete(imprime) and '<img' not in entete(imprime)
      and '<div>D-Technology</div>' in pied(imprime) and '<img' not in pied(imprime), entete(imprime))
check('paramètres : sans logo, ni aperçu du logo actuel ni bouton de retrait',
      '<div class="apercu-logo"><img src=' not in c.get('/parametres').text and 'onclick="retirerLogo' not in c.get('/parametres').text)
envoyer_logo(marges)                                  # un logo reste en place pour la suite des essais

# ── Mot de passe / déconnexion ──
post(c, '/compte/mot-de-passe', {'actuel': 'faux', 'nouveau': 'Nouveau-123456', 'confirmation': 'Nouveau-123456'})
post(c, '/compte/mot-de-passe', {'actuel': MDP, 'nouveau': 'Nouveau-123456', 'confirmation': 'Nouveau-123456'})
post(c, '/logout')
check('déconnecté', c.get('/').status_code == 302)
check('après déconnexion : page de connexion affichée, code société proposé', c.get('/login').status_code == 200 and 'value="test"' in c.get('/login').text)
check('ancien mot de passe refusé', refusee(connexion(c, 'admin', MDP)))
check('nouveau mot de passe accepté', connexion(c, 'admin', 'Nouveau-123456').status_code == 302)

# ── Français uniquement : aucun écran ne contient de texte arabe ──
EMOJI = re.compile('[\U0001F300-\U0001FAFF☀-➿⏩-⏿⬀-⯿＋▶]')
avec_emoji, sans_icone = [], []
for url in ('/', '/documents?type=facture', '/documents/new?type=facture', '/documents/new?type=achat', f'/documents/{fa}', f'/documents/{fa2}/edit',
            f'/documents/{fa}/pdf', '/clients', '/fournisseurs', '/clients/new', '/articles', '/echeancier', '/retenues', '/exports', '/tva',
            '/exercices', '/parametres', '/utilisateurs', '/journal', '/compte'):
    r = c.get(url)
    check(f'français seulement : {url}', r.status_code == 200 and not ARABE.search(r.text) and 'lang="fr"' in r.text, r.status_code)
    if EMOJI.search(r.text):
        avec_emoji.append(url)
    if '<svg class="ic"' not in r.text:
        sans_icone.append(url)
page_connexion = A.app.test_client().get('/login').text
check('français seulement : page de connexion', not ARABE.search(page_connexion))

# ── Icônes : pictogrammes au trait partout, plus aucun emoji ──
check('icônes : aucun emoji dans les écrans', avec_emoji == [] and not EMOJI.search(page_connexion), avec_emoji)
check('icônes : chaque écran affiche des pictogrammes SVG', sans_icone == [], sans_icone)
accueil = c.get('/').text
menu = accueil[accueil.index('<aside'):accueil.index('</aside>')]
# 21 lignes de menu, chacune avec son icône, plus la croix qui referme le menu sur téléphone
check('icônes : chaque ligne du menu a la sienne (21 liens, 21 icônes)',
      menu.count('class="nav-link') == 21 and menu.count('<svg class="ic"') == 22 and menu.count('class="fermer-menu"') == 1,
      (menu.count('class="nav-link'), menu.count('<svg class="ic"')))
check('icônes : la page affichée est signalée dans le menu', menu.count('aria-current="page"') == 1 and 'nav-link active" aria-current="page"' in menu)
check('icônes : chaque type de document et de tiers a une icône connue',
      all(d['icon'] in A.icones.ICONES for d in list(A.DOC_TYPES.values()) + list(A.TIERS_TYPES.values())))
t = c.get('/documents?type=facture').text
check('icônes : un bouton réduit à une icône garde un libellé lisible', 'title="Ouvrir" aria-label="Ouvrir"' in t and 'title="Imprimer" aria-label="Imprimer"' in t)

# ── Logo du logiciel ──
anonyme = A.app.test_client()
r = anonyme.get('/static/logo-fonce.png')
check('logo : servi sans connexion (la page de connexion en a besoin)', r.status_code == 200 and r.mimetype == 'image/png' and r.data[:4] == b'\x89PNG', r.status_code)
check('logo : affiché sur la page de connexion, avec l\'icône de l\'onglet', '/static/logo-fonce.png' in page_connexion and 'rel="icon"' in page_connexion and '/static/favicon.png' in page_connexion)
check('logo : affiché dans le menu, avec l\'icône de l\'onglet', '/static/logo-clair.png' in menu and '/static/favicon.png' in c.get('/').text)
check('logo : un fichier inexistant ou hors du dossier ne sort pas', anonyme.get('/static/absent.png').status_code == 404 and anonyme.get('/static/../app.py').status_code in (302, 404))

# ── Téléphone ──
barre = accueil[accueil.index('<header class="barre">'):accueil.index('</header>')]
check('téléphone : barre du haut avec le bouton du menu, relié au menu',
      'class="burger" aria-label="Ouvrir le menu" aria-expanded="false" aria-controls="menu"' in barre
      and accueil.count('<aside class="side" id="menu">') == 1 and '<div class="voile"></div>' in accueil)
check('téléphone : raccourci « nouvelle facture » dans la barre', 'class="plus" href="/documents/new?type=facture" aria-label="Nouvelle facture"' in barre)
check("téléphone : écran annoncé au navigateur, fiche d'application et icône sur chaque page",
      all(m in page for page in (accueil, page_connexion)
          for m in ('name="viewport" content="width=device-width, initial-scale=1.0"', 'rel="manifest" href="/static/manifest.json"',
                    'name="theme-color" content="#3A4030"', 'rel="apple-touch-icon" href="/static/icone-apple.png"')))
r = anonyme.get('/static/manifest.json')
fiche = r.get_json(force=True, silent=True) or {}
check("téléphone : fiche d'application servie sans connexion", r.status_code == 200 and 'json' in r.mimetype and fiche.get('name') == A.APP_NAME, (r.status_code, r.mimetype))
# Les adresses de la fiche sont relatives à son propre emplacement (/static/manifest.json)
from urllib.parse import urljoin
check("téléphone : la fiche ouvre l'accueil du logiciel", urljoin('/static/manifest.json', fiche.get('start_url', 'x')) == '/' and urljoin('/static/manifest.json', fiche.get('scope', 'x')) == '/')
images = [anonyme.get(urljoin('/static/manifest.json', i['src'])) for i in fiche.get('icons', [])] + [anonyme.get('/static/icone-apple.png')]
check("téléphone : icônes d'écran d'accueil servies sans connexion", len(images) == 4 and all(i.status_code == 200 and i.mimetype == 'image/png' for i in images),
      [(i.status_code, i.mimetype) for i in images])
check('téléphone : liste des factures — colonnes secondaires masquées, filtres repliables',
      t.count('<th class="num" data-mobile="non">') == 2 and 'class="btn btn-secondary bascule-filtres"' in t and 'id="filtres"' in t,
      t.count('<th class="num" data-mobile="non">'))
check('téléphone : liste des comptes affichée en fiches', '<table data-cartes="oui">' in c.get('/utilisateurs').text)
check('téléphone : le script qui met les tableaux en fiches est sur chaque écran', "table.classList.add('t-cartes')" in accueil and "table.classList.add('t-cartes')" in t)

# ── Montants en lettres ──
cas = {0: 'Zéro dinar', 1: 'Un dinar', 70: 'Soixante-dix dinars', 71: 'Soixante-et-onze dinars',
       80: 'Quatre-vingts dinars', 81: 'Quatre-vingt-un dinars', 90: 'Quatre-vingt-dix dinars',
       91: 'Quatre-vingt-onze dinars', 200: 'Deux cents dinars', 201: 'Deux cent un dinars',
       1000: 'Mille dinars', 80000: 'Quatre-vingt mille dinars', 200000: 'Deux cent mille dinars',
       1000000: 'Un million de dinars', 1234.56: 'Mille deux cent trente-quatre dinars et cinq cent soixante millimes',
       1.9996: 'Deux dinars', 0.001: 'Zéro dinar et un millime'}
for n, attendu in cas.items():
    check(f'lettres {n}', mel(n) == attendu, mel(n))

b.fin()
