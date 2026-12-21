"""Test de migrate_sqlite.py : ancienne base SQLite (schéma d'origine) -> PostgreSQL temporaire."""
import os, shutil, sqlite3, subprocess, sys, tempfile
import pgserver

APP_DIR = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
tmp = tempfile.mkdtemp(prefix='pgmig_')
pg = pgserver.get_server(os.path.join(tmp, 'pg'), cleanup_mode='stop')
env = dict(os.environ, DATABASE_URL=pg.get_uri(), ADMIN_PASSWORD='x-test-123456', SECRET_KEY='t',
           PYTHONIOENCODING='utf-8', PYTHONUTF8='1')
old = os.path.join(tmp, 'facturation.db')

# ── Ancienne base : schéma d'origine SANS les colonnes ajoutées plus tard (langue, debut_num…) ──
s = sqlite3.connect(old)
s.executescript("""
CREATE TABLE cabinet (id INTEGER PRIMARY KEY DEFAULT 1, raison_sociale TEXT DEFAULT '', matricule_fiscal TEXT DEFAULT '',
  adresse TEXT DEFAULT '', tel TEXT DEFAULT '', email TEXT DEFAULT '', rib TEXT DEFAULT '', timbre REAL DEFAULT 1.000,
  mention_legale TEXT DEFAULT '', logo_url TEXT DEFAULT '', prefix_devis TEXT DEFAULT 'D', prefix_facture TEXT DEFAULT 'F',
  prefix_avoir TEXT DEFAULT 'A', num_format TEXT DEFAULT '{prefix}-{year}-{num:04d}', tva_rates TEXT DEFAULT '0,7,13,19',
  exercice_courant TEXT DEFAULT '');
CREATE TABLE clients (id INTEGER PRIMARY KEY AUTOINCREMENT, raison_sociale TEXT DEFAULT '', matricule_fiscal TEXT DEFAULT '',
  adresse TEXT DEFAULT '', tel TEXT DEFAULT '', email TEXT DEFAULT '', notes TEXT DEFAULT '',
  created_at TEXT DEFAULT (datetime('now','localtime')), updated_at TEXT DEFAULT (datetime('now','localtime')));
CREATE TABLE documents (id INTEGER PRIMARY KEY AUTOINCREMENT, type TEXT DEFAULT 'facture', numero TEXT DEFAULT '',
  client_id INTEGER, date_doc TEXT DEFAULT '', date_echeance TEXT DEFAULT '', exercice TEXT DEFAULT '',
  statut TEXT DEFAULT 'brouillon', notes TEXT DEFAULT '', avec_timbre INTEGER DEFAULT 0, verrouille INTEGER DEFAULT 0,
  origine_id INTEGER, created_at TEXT DEFAULT (datetime('now','localtime')), updated_at TEXT DEFAULT (datetime('now','localtime')));
CREATE TABLE exercices (id INTEGER PRIMARY KEY AUTOINCREMENT, annee TEXT NOT NULL, libelle TEXT DEFAULT '',
  date_debut TEXT DEFAULT '', date_fin TEXT DEFAULT '', actif INTEGER DEFAULT 0, created_at TEXT DEFAULT (datetime('now','localtime')));
CREATE TABLE lignes (id INTEGER PRIMARY KEY AUTOINCREMENT, document_id INTEGER NOT NULL, ordre INTEGER DEFAULT 0,
  description TEXT DEFAULT '', quantite REAL DEFAULT 1, prix_unitaire REAL DEFAULT 0, tva REAL DEFAULT 19, remise REAL DEFAULT 0);

INSERT INTO cabinet (id, raison_sociale, matricule_fiscal, timbre, prefix_facture, prefix_devis, prefix_avoir, exercice_courant, logo_url)
  VALUES (1, 'Cabinet Test', '999', 1.0, 'FA', 'DEV', 'AV', '2025', '/facturation/logo/logo_cabinet.png');
INSERT INTO clients (id, raison_sociale, matricule_fiscal) VALUES (3, 'Client Un', 'MF1'), (7, 'عميل عربي', 'MF2');
INSERT INTO exercices (annee, libelle, actif) VALUES ('2025', 'Exercice 2025', 1), ('2025', 'doublon', 0);

-- id 10 : devis converti ; id 11 : facture issue du devis, payée, timbre, verrouillée
INSERT INTO documents (id, type, numero, client_id, date_doc, exercice, statut) VALUES (10, 'devis', 'DEV-2025-0001', 3, '2025-01-10', '2025', 'valide');
INSERT INTO documents (id, type, numero, client_id, date_doc, date_echeance, exercice, statut, avec_timbre, verrouille, origine_id)
  VALUES (11, 'facture', 'FA-2025-0041', 3, '2025-01-15', '2025-02-15', '2025', 'paye', 1, 1, 10);
-- id 12 : facture brouillon, date vide, exercice vide, client supprimé
INSERT INTO documents (id, type, numero, client_id, date_doc, exercice, statut, created_at) VALUES (12, 'facture', 'FA-2025-0042', 99, '', '', 'brouillon', '2025-03-02 10:00:00');
-- id 13 : numéro en double ; id 14 : avoir sur la 11 ; id 15 : devis non converti
INSERT INTO documents (id, type, numero, client_id, date_doc, exercice, statut) VALUES (13, 'facture', 'FA-2025-0042', 7, '2025-03-05', '2025', 'annule');
INSERT INTO documents (id, type, numero, client_id, date_doc, exercice, statut, origine_id) VALUES (14, 'avoir', 'AV-2025-0001', 3, '2025-03-06', '2025', 'valide', 11);
INSERT INTO documents (id, type, numero, client_id, date_doc, exercice, statut) VALUES (15, 'devis', 'DEV-2025-0002', 7, '2025-04-01', '2025', 'valide');

INSERT INTO lignes (document_id, ordre, description, quantite, prix_unitaire, tva, remise) VALUES
  (10, 0, 'Étude', 1, 500, 19, 0), (11, 0, 'Étude', 1, 500, 19, 0), (11, 1, 'Frais', 3, 33.333, 7, 10),
  (12, 0, 'X', 2, 10.5, 13, 0), (13, 0, 'Y', 1, 100, 19, 0), (14, 0, 'Étude', 1, 500, 19, 0),
  (15, 0, 'Z', 1, 75, 0, 0), (555, 0, 'ligne orpheline', 1, 9999, 19, 0);
-- l'ancienne version permettait d'établir une facture en arabe
ALTER TABLE documents ADD COLUMN langue TEXT DEFAULT 'fr';
UPDATE documents SET langue = 'ar' WHERE id = 11;
""")
s.commit(); s.close()

fails = []
def check(name, cond, info=''):
    print(('OK   ' if cond else 'FAIL ') + name + (f'   [{info}]' if not cond else ''))
    if not cond: fails.append(name)

SOC, SCH = 'cabinet', 'soc_cabinet'      # société qui reçoit l'ancienne base
def run(*a, societe=('--societe', SOC)):
    r = subprocess.run([sys.executable, 'migrate_sqlite.py', old, *societe, *a], cwd=APP_DIR, env=env,
                       capture_output=True, text=True, encoding='utf-8')
    return r.returncode, r.stdout + r.stderr

os.environ.update(DATABASE_URL=env['DATABASE_URL'], ADMIN_PASSWORD='x-test-123456', SKIP_INIT_DB='1')
sys.path.insert(0, APP_DIR)
import app as A
def one(q, p=(), sch=SCH):
    with A.connect(sch) as c: return c.execute(q, p).fetchone()
def rows(q, p=(), sch=SCH):
    with A.connect(sch) as c: return c.execute(q, p).fetchall()

code, out = run(); print(out)
check("aucune société : la reprise s'arrête et dit quoi faire", code != 0 and "créez-la d'abord" in out.lower(), out)
A.init_db()
A.creer_espace(SOC, 'Cabinet', 'admin', 'x-test-123456')
A.creer_espace('voisine', 'Société voisine', 'admin', 'x-test-123456')
with A.connect('soc_voisine') as _c:
    _c.execute("INSERT INTO tiers (type, raison_sociale) VALUES ('client', 'Client de la voisine')")
code, out = run(societe=())
check('société non indiquée : refus, liste des sociétés', code != 0 and '--societe' in out and 'cabinet, voisine' in out, out)
code, out = run(societe=('--societe', 'inconnue'))
check('société inconnue : refus', code != 0 and 'inconnue' in out and one("SELECT COUNT(*) n FROM documents")['n'] == 0, out)

code, out = run('--essai'); print(out)
check('simulation : code 0, rien écrit', code == 0 and 'Simulation' in out and one("SELECT COUNT(*) n FROM documents")['n'] == 0, out)
code, out = run(); print(out)
check('migration : code 0', code == 0 and 'Migration enregistrée' in out, out)
check('2 clients, ids conservés', [r['id'] for r in rows("SELECT id FROM tiers ORDER BY id")] == [3, 7])
check('6 documents, ids conservés', [r['id'] for r in rows("SELECT id FROM documents ORDER BY id")] == [10, 11, 12, 13, 14, 15])
check('7 lignes (orpheline écartée)', one("SELECT COUNT(*) n FROM lignes")['n'] == 7)
d = {r['id']: r for r in rows(A.DOC_SELECT + " ORDER BY d.id")}
check('devis converti = valide, autre devis = en_cours', d[10]['statut'] == 'valide' and d[15]['statut'] == 'en_cours')
check('facture 11 : payée, verrouillée, timbre, origine, échéance',
      d[11]['statut'] == 'paye' and d[11]['verrouille'] and d[11]['timbre'] == 1.0 and d[11]['origine_id'] == 10
      and str(d[11]['date_echeance']) == '2025-02-15' and d[11]['seq'] == 41, d[11])
check('facture 11 : totaux 589.999 HT / 101.300 TVA / net 692.299',
      (round(d[11]['total_ht'], 3), round(d[11]['total_tva'], 3), round(d[11]['total_net'], 3)) == (589.999, 101.3, 692.299),
      (d[11]['total_ht'], d[11]['total_tva'], d[11]['total_net']))
check('facture 11 déjà payée : règlement de reprise de 692.299',
      round(d[11]['regle'], 3) == 692.299
      and rows("SELECT mode, cree_par FROM reglements") == [{'mode': 'autre', 'cree_par': 'reprise'}], d[11]['regle'])
# L'avoir 14 (595 TTC) a été créé à partir de cette facture déjà payée : le client a un crédit de 595
check("facture 11 : l'avoir lié de 595 laisse un trop-perçu de 595",
      round(d[11]['avoirs_net'], 3) == 595.0 and round(d[11]['reste'], 3) == -595.0, (d[11]['avoirs_net'], d[11]['reste']))
check('facture 12 non payée : reste dû entier, aucune reprise', round(d[12]['reste'], 3) == round(d[12]['total_net'], 3) and d[12]['regle'] == 0)
check('facture 12 : brouillon->en_cours, date reprise de created_at, exercice déduit, client absent',
      d[12]['statut'] == 'en_cours' and str(d[12]['date_doc']) == '2025-03-02' and d[12]['exercice'] == '2025' and d[12]['tiers_id'] is None, d[12])
check('doublon renommé, annulé conservé', d[13]['numero'] == 'FA-2025-0042-DOUBLON-13' and d[13]['statut'] == 'annule', d[13]['numero'])
check('avoir : valide->en_cours, origine 11', d[14]['statut'] == 'en_cours' and d[14]['origine_id'] == 11)
check('société reprise, logo à réimporter', one("SELECT raison_sociale, exercice_courant, logo_url FROM societe") ==
      {'raison_sociale': 'Cabinet Test', 'exercice_courant': '2025', 'logo_url': ''})
check('exercice 2025 unique et actif', rows("SELECT annee, actif, debut_num FROM exercices") == [{'annee': '2025', 'actif': True, 'debut_num': 1}])
check('avertissements affichés', all(k in out for k in ('DOUBLON', 'introuvable', 'logo', 'étaient en arabe')), out)

# L'application fonctionne sur les données migrées : numéro suivant, nouvel id, pages
c = A.app.test_client(); H = {'Origin': 'http://localhost'}
c.post('/login', data={'societe': SOC, 'username': 'admin', 'password': 'x-test-123456'}, headers=H)
c.post('/compte/mot-de-passe', data={'actuel': 'x-test-123456', 'nouveau': 'Migration-Test-77', 'confirmation': 'Migration-Test-77'}, headers=H)
check('numéro suivant FA-2025-0043', c.get('/api/next-numero?type=facture&exercice=2025').json == {'numero': 'FA-2025-0043'})
r = c.post('/documents/new', data={'type': 'facture', 'client_id': '7', 'exercice': '2025', 'date_doc': '2025-05-01',
                                   'desc_0': 'Nouveau', 'qte_0': '1', 'pu_0': '10', 'tva_0': '19'}, headers=H)
check('nouvelle facture après migration (id 16)', r.status_code == 302 and r.headers['Location'].endswith('/documents/16'), r.headers.get('Location'))
r = c.post('/clients/new', data={'raison_sociale': 'Après migration'}, headers=H)
check('nouveau client après migration (id 8)', one("SELECT MAX(id) m FROM tiers")['m'] == 8)
for u in ('/', '/documents?type=facture&exercice=2025', '/documents/11', '/documents/11/pdf', '/documents/14', '/clients',
          '/exercices', '/tva?du=2025-01-01&au=2025-12-31'):
    check(f'page {u}', c.get(u).status_code == 200)

code, out = run()
check('2e lancement refusé sans --vider', code != 0 and '--vider' in out and one("SELECT COUNT(*) n FROM documents")['n'] == 7, out)
code, out = run('--vider')
check('--vider remplace proprement', code == 0 and one("SELECT COUNT(*) n FROM documents")['n'] == 6 and one("SELECT COUNT(*) n FROM users")['n'] == 1, out)
check("la société voisine n'a jamais été touchée (ni par la reprise, ni par --vider)",
      rows("SELECT raison_sociale FROM tiers", sch='soc_voisine') == [{'raison_sociale': 'Client de la voisine'}]
      and one("SELECT COUNT(*) n FROM documents", sch='soc_voisine')['n'] == 0 and one("SELECT COUNT(*) n FROM users", sch='soc_voisine')['n'] == 1)

print('\nÉCHECS :', fails if fails else 'aucun')
pg.cleanup(); shutil.rmtree(tmp, ignore_errors=True)
sys.exit(1 if fails else 0)
