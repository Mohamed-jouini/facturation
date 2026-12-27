# Suite de tests de sécurité — exécutée à la fin de test_users.py (mêmes variables : A, adm, client, post…)
import re as _re

# ── Politique de mot de passe ──
mk2 = lambda u, pw: flash_de(adm, post(adm, '/utilisateurs/new', {'username': u, 'role': 'utilisateur', 'password': pw, 'confirmation': pw}))
check('politique : sans chiffre refusé', 'une lettre et un chiffre' in mk2('pol1', 'SansChiffreDuTout'))
check('politique : sans lettre refusé', 'une lettre et un chiffre' in mk2('pol2', '12345678901234'))
check('politique : contient identifiant refusé', 'ne doit pas contenir' in mk2('nadia', 'Nadia-2026-xx'))
check('politique : aucun compte créé', one("SELECT COUNT(*) n FROM users WHERE username IN ('pol1','pol2','nadia')")['n'] == 0)

# ── Mot de passe provisoire : changement imposé à la première connexion ──
mk2('nour', 'Provisoire-2026')
nour, r = client('nour', 'Provisoire-2026')
check('provisoire : connexion acceptée', r.status_code == 302)
check('provisoire : toute page renvoie vers Mon compte', nour.get('/documents?type=facture').headers.get('Location') == '/compte' and nour.get('/api/clients').status_code == 403)
post(nour, '/clients/new', {'raison_sociale': 'Interdit avant changement'})
check('provisoire : aucune action possible', one("SELECT COUNT(*) n FROM tiers WHERE raison_sociale='Interdit avant changement'")['n'] == 0)
r = post(nour, '/compte/mot-de-passe', {'actuel': 'Provisoire-2026', 'nouveau': 'Provisoire-2026', 'confirmation': 'Provisoire-2026'})
check('provisoire : même mot de passe refusé', 'différent' in flash_de(nour, r))
post(nour, '/compte/mot-de-passe', {'actuel': 'Provisoire-2026', 'nouveau': 'Definitif-Code-55', 'confirmation': 'Definitif-Code-55'})
check('provisoire : accès ouvert après changement', nour.get('/documents?type=facture').status_code == 200)

# ── Sessions ──
nour2, _ = client('nour', 'Definitif-Code-55')
check('2 sessions ouvertes', nour.get('/').status_code == 200 and nour2.get('/').status_code == 200)
post(nour, '/compte/mot-de-passe', {'actuel': 'Definitif-Code-55', 'nouveau': 'Troisieme-Code-66', 'confirmation': 'Troisieme-Code-66'})
check('changement de mot de passe : autre session déconnectée', nour.get('/').status_code == 200 and nour2.get('/').status_code == 302)
uid_nour = one("SELECT id FROM users WHERE username='nour'")['id']
post(adm, f'/utilisateurs/{uid_nour}/mot-de-passe', {'password': 'Reinit-Admin-88', 'confirmation': 'Reinit-Admin-88'})
check('réinitialisation par admin : session coupée + mot de passe provisoire',
      nour.get('/').status_code == 302 and '/login' in nour.get('/').headers['Location'] and one("SELECT doit_changer d FROM users WHERE id=%s", (uid_nour,))['d'])
vieux, _ = client('admin', 'Admin-Test-1234')
with vieux.session_transaction() as sess:
    sess['t0'] = sess['t0'] - 13 * 3600
check('session de plus de 12 h : reconnexion exigée', vieux.get('/').status_code == 302 and '/login' in vieux.get('/').headers['Location'])
faux = A.app.test_client()
with faux.session_transaction() as sess:
    sess['uid'] = 1
check('session forgée sans version : refusée', faux.get('/').status_code == 302)

# ── En-têtes et cookie ──
r = adm.get('/')
h = r.headers
check('CSP', "frame-ancestors 'none'" in h.get('Content-Security-Policy', '') and "object-src 'none'" in h['Content-Security-Policy'])
check('en-têtes : nosniff, anti-cadre, no-store', h.get('X-Content-Type-Options') == 'nosniff' and h.get('X-Frame-Options') == 'DENY' and h.get('Cache-Control') == 'no-store')
check('en-têtes sur la page de connexion aussi', 'Content-Security-Policy' in A.app.test_client().get('/login').headers)
c2 = A.app.test_client()
r = c2.post('/login', data={'societe': SOC, 'username': 'admin', 'password': 'Admin-Test-1234'}, headers=H)
cookies = {x.split('=', 1)[0]: x for x in r.headers.getlist('Set-Cookie')}
ck = cookies.get('facturna_session', '')
check('cookie de session HttpOnly + SameSite', 'HttpOnly' in ck and 'SameSite=Lax' in ck, ck[:80])
ck = cookies.get('facturna_societe', '')
check('cookie du code société : HttpOnly + SameSite, sans rien de secret', ck.startswith('facturna_societe=principal;') and 'HttpOnly' in ck and 'SameSite=Lax' in ck, ck[:80])
check('en-tête Host inconnu refusé', A.app.test_client().get('/login', headers={'Host': 'evil.example'}).status_code == 400)
check('en-tête Host du domaine accepté', A.app.test_client().get('/login', headers={'Host': 'facturna.test'}).status_code == 200)

# ── Paramètres : adresse du logo ──
post(adm, '/parametres', {'raison_sociale': 'S', 'logo_url': 'javascript:alert(1)'})
check('logo_url javascript: rejetée', one("SELECT logo_url u FROM societe")['u'] == '')
post(adm, '/parametres', {'raison_sociale': 'S', 'logo_url': 'https://exemple.tn/logo.png'})
check('logo_url https acceptée', one("SELECT logo_url u FROM societe")['u'] == 'https://exemple.tn/logo.png')
check('fichier hors logo non servi', adm.get('/logo/..%2Fapp.py').status_code == 404 and adm.get('/logo/secret.txt').status_code == 404)

# ── Injection SQL / XSS (données hostiles) ──
post(adm, '/clients/new', {'raison_sociale': "Robert'); DROP TABLE documents;--", 'notes': '<script>alert(1)</script>'})
post(adm, '/clients/new', {'raison_sociale': '<img src=x onerror=alert(1)>'})
check('injection SQL sans effet', one("SELECT COUNT(*) n FROM documents")['n'] >= 1 and one("SELECT COUNT(*) n FROM tiers WHERE raison_sociale LIKE 'Robert%%'")['n'] == 1)
t = adm.get('/clients').text
check('XSS neutralisé (HTML échappé)', '<img src=x onerror' not in t and '&lt;img src=x onerror' in t)
check('filtre hostile sur les listes', adm.get("/documents?type=facture&client_id=1%20OR%201=1&exercice='%3B--").status_code == 200)
check('journal : filtre hostile', adm.get("/journal?q=%25'%3B DROP TABLE journal%3B--").status_code == 200 and one("SELECT COUNT(*) n FROM journal")['n'] > 0)

# ── Journal d'audit ──
r = adm.get('/journal'); t = r.text
check('journal : page admin', r.status_code == 200 and 'Connexion' in t and 'Accès refusé' in t)
check('journal : modifications tracées', one("SELECT COUNT(*) n FROM journal WHERE action='Modification' AND detail LIKE '%%créé%%'")['n'] >= 3)
check('journal : refus tracés', one("SELECT COUNT(*) n FROM journal WHERE action='Accès refusé'")['n'] >= 5)
tout = ' '.join(r['detail'] + r['username'] for r in A.connect(SCH).execute("SELECT detail, username FROM journal").fetchall())
check('journal : aucun mot de passe', not any(m in tout for m in ('Motdepasse-1', 'Admin-Test-1234', 'Provisoire-2026', 'Reinit-Admin-88')))
check('journal : interdit aux non-admins', nour.get('/journal').status_code == 302 and client('sami', 'Reinit-Code-99')[0].get('/journal').status_code == 302)

# ── Blocage des tentatives de connexion (en dernier : il verrouille l'adresse de test) ──
mk2('karim', 'Karim-Inconnu-12'.replace('Karim', 'Compte'))
ano = A.app.test_client()
essai = lambda u, pw, soc=SOC: ano.post('/login', data={'societe': soc, 'username': u, 'password': pw}, headers=H)
codes = [essai('karim', 'mauvais-%d' % i).status_code for i in range(5)]
check('5 échecs : encore des refus ordinaires (retour à la page de connexion)', codes == [303] * 5, codes)
r = essai('karim', 'Compte-Inconnu-12')
check('6e essai bloqué même avec le bon mot de passe', r.status_code == 303 and 'Trop de tentatives' in ano.get(r.headers['Location']).text)
check('blocage partagé (base de données, pas la mémoire)', one("SELECT COUNT(*) n FROM journal WHERE action='Connexion bloquée'")['n'] == 1)
check('autre compte non bloqué', client('admin', 'Admin-Test-1234')[1].status_code == 302)
# Balayage réparti sur plusieurs codes société (dont des codes inexistants) : le décompte par adresse est commun
reponses = [essai('fantome%d' % i, 'x', soc=(SOC, 'inconnue', 'autre%d' % i)[i % 3]) for i in range(20)]
bloque, r = client('admin', 'Admin-Test-1234')
check("balayage d'identifiants et de codes société : adresse bloquée, même pour le bon mot de passe d'un autre compte",
      'Trop de tentatives' in ano.get(reponses[-1].headers['Location']).text and r.status_code == 303
      and 'Trop de tentatives' in bloque.get(r.headers['Location']).text, [x.status_code for x in reponses[-3:]])
console = A.app.test_client()
r = console.post('/plateforme/login', data={'username': 'admin', 'password': 'Admin-Test-1234'}, headers=H)
check('console de la plateforme bloquée aussi pour cette adresse',
      r.status_code == 303 and r.headers['Location'] == '/plateforme/login' and 'Trop de tentatives' in console.get('/plateforme/login').text)
check('codes société inconnus notés dans le journal de la plateforme, pas dans celui de la société',
      one("SELECT COUNT(*) n FROM public.plateforme_journal WHERE action='Connexion échouée' AND espace='inconnue'")['n'] >= 1
      and one("SELECT COUNT(*) n FROM journal WHERE username LIKE 'fantome%%' AND action='Connexion échouée'")['n'] <= 7)
with A.connect() as _c:
    _c.execute("UPDATE public.tentatives SET ts = ts - INTERVAL '16 minutes'")
check('déblocage automatique après 15 minutes', client('admin', 'Admin-Test-1234')[1].status_code == 302)
