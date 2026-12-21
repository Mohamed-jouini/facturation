#!/usr/bin/env python3
"""
Reprise des données de l'ancienne base SQLite (facturation.db) dans l'espace d'une société.

    python migrate_sqlite.py /chemin/facturation.db --societe CODE            # espace encore vide
    python migrate_sqlite.py /chemin/facturation.db --societe CODE --vider    # remplace ses données
    python migrate_sqlite.py /chemin/facturation.db --societe CODE --essai    # simulation : rien n'est enregistré

CODE est le code de la société, créée au préalable dans la console de la plateforme (/plateforme).
Seul l'espace de cette société est touché ; ses utilisateurs et ceux des autres sociétés ne changent pas.
Tout se fait dans une seule transaction : en cas d'erreur, rien n'est modifié.
"""
import os
import re
import sqlite3
import sys
from datetime import date, datetime

os.environ['SKIP_INIT_DB'] = '1'
import app as A  # noqa: E402

RE_TS = re.compile(r'^\d{4}-\d{2}-\d{2}( \d{2}:\d{2}(:\d{2})?)?$')
FORMATS_SANS_TIRET = ('{prefix}{year_short}{num:04d}', '{prefix}{num:04d}')


def d_or_none(v):
    try:
        return datetime.strptime(str(v or '').strip()[:10], '%Y-%m-%d').date()
    except ValueError:
        return None


def ts_or_none(v):
    v = str(v or '').strip()
    return v if RE_TS.match(v) else None


def num(v, default=0.0, lo=None, hi=None):
    return A.to_num(v, default, lo, hi)


def table(src, name):
    """Lignes d'une table SQLite sous forme de dict ([] si la table n'existe pas)."""
    if not src.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone():
        return []
    return [dict(r) for r in src.execute(f"SELECT * FROM {name} ORDER BY id")]


def seq_de(numero, fmt):
    """Retrouve le numéro d'ordre dans 'FA-2026-0087' → 87 (None si introuvable)."""
    groupes = re.findall(r'\d+', numero or '')
    if not groupes:
        return None
    dernier = groupes[-1]
    if fmt in FORMATS_SANS_TIRET and len(dernier) > 4:
        dernier = dernier[-4:]          # FA260087 → 0087
    n = int(dernier)
    return n if 0 < n < 2_000_000_000 else None


def total_sqlite(src):
    r = src.execute("""SELECT COUNT(*), COALESCE(SUM(quantite * prix_unitaire * (1 - remise / 100.0)), 0)
                       FROM lignes WHERE document_id IN (SELECT id FROM documents)""").fetchone()
    return r[0], r[1]


def main():
    arguments = sys.argv[1:]
    code = None
    if '--societe' in arguments:          # « --societe CODE » : l'espace qui reçoit les données
        i = arguments.index('--societe')
        code = arguments[i + 1].strip().lower() if i + 1 < len(arguments) else ''
        del arguments[i:i + 2]
    args = [a for a in arguments if not a.startswith('--')]
    opts = {a for a in arguments if a.startswith('--')}
    if len(args) != 1 or opts - {'--vider', '--essai'}:
        sys.exit(__doc__)
    if not os.path.isfile(args[0]):
        sys.exit(f"Fichier introuvable : {args[0]}")
    essai = '--essai' in opts
    avert = []

    src = sqlite3.connect(f"file:{args[0]}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row

    A.init_db()                           # crée ou met à niveau les tables PostgreSQL si besoin
    with A.connect() as c:
        connues = [r['code'] for r in c.execute(
            """SELECT e.code FROM public.espaces e
               WHERE EXISTS (SELECT 1 FROM pg_namespace n WHERE n.nspname = 'soc_' || e.code)
               ORDER BY e.code""").fetchall()]
    if not code:
        sys.exit("Indiquez la société qui reçoit les données :  --societe CODE\n"
                 + (f"Sociétés existantes : {', '.join(connues)}" if connues else
                    "Aucune société n'existe encore : créez-la d'abord dans la console (/plateforme)."))
    if code not in connues:
        sys.exit(f"Société « {code} » inconnue. "
                 + (f"Sociétés existantes : {', '.join(connues)}" if connues else
                    "Créez-la d'abord dans la console (/plateforme)."))
    pg = A.connect(A.PREFIXE_SCHEMA + code)     # cette connexion ne voit que l'espace de la société
    x = pg.execute

    nb = x("SELECT (SELECT COUNT(*) FROM documents) + (SELECT COUNT(*) FROM tiers) AS n").fetchone()['n']
    if nb and '--vider' not in opts:
        sys.exit(f"La société « {code} » contient déjà {nb} document(s)/tiers. Relancez avec --vider "
                 "pour les REMPLACER par ceux de l'ancienne base (faites d'abord une sauvegarde).")
    x("TRUNCATE lignes, documents, tiers, exercices RESTART IDENTITY CASCADE")

    # ── Société (ancienne table « cabinet ») ──
    cab = (table(src, 'cabinet') or [{}])[0]
    fmt = cab.get('num_format') or ''
    if fmt not in dict(A.NUM_FORMATS):
        if fmt:
            avert.append(f"Format de numérotation inconnu « {fmt} » remplacé par le format standard.")
        fmt = A.NUM_FORMATS[0][0]
    timbre = num(cab.get('timbre'), 1.0, lo=0)
    logo = (cab.get('logo_url') or '').strip()
    if logo and not logo.startswith(('http://', 'https://')):
        avert.append("Le logo était stocké sur l'ancien serveur : réimportez-le dans Paramètres → Logo.")
        logo = ''
    ex_courant = str(cab.get('exercice_courant') or '').strip()
    if not re.fullmatch(r'\d{4}', ex_courant):
        ex_courant = ''
    if cab:
        x("""UPDATE societe SET raison_sociale=%s, matricule_fiscal=%s, adresse=%s, tel=%s, email=%s,
                 rib=%s, timbre=%s, mention_legale=%s, logo_url=%s, prefix_devis=%s, prefix_facture=%s,
                 prefix_avoir=%s, num_format=%s, tva_rates=%s, exercice_courant=%s WHERE id=1""",
          (cab.get('raison_sociale') or '', cab.get('matricule_fiscal') or '', cab.get('adresse') or '',
           cab.get('tel') or '', cab.get('email') or '', cab.get('rib') or '', timbre,
           cab.get('mention_legale') or '', logo, (cab.get('prefix_devis') or 'DEV')[:8],
           (cab.get('prefix_facture') or 'FA')[:8], (cab.get('prefix_avoir') or 'AV')[:8], fmt,
           cab.get('tva_rates') or '0,7,13,19', ex_courant))

    # ── Clients → tiers ──
    clients = table(src, 'clients')
    for c in clients:
        x("""INSERT INTO tiers (id, type, raison_sociale, matricule_fiscal, adresse, tel, email, notes,
                                created_at, updated_at)
             VALUES (%s,'client',%s,%s,%s,%s,%s,%s, COALESCE(%s::timestamp, now()), COALESCE(%s::timestamp, now()))""",
          (c['id'], c.get('raison_sociale') or '', c.get('matricule_fiscal') or '', c.get('adresse') or '',
           c.get('tel') or '', c.get('email') or '', c.get('notes') or '',
           ts_or_none(c.get('created_at')), ts_or_none(c.get('updated_at'))))
    ids_clients = {c['id'] for c in clients}

    # ── Documents ──
    docs = table(src, 'documents')
    ids_docs = {d['id'] for d in docs}
    devis_factures = {d['origine_id'] for d in docs if d.get('type') == 'facture' and d.get('origine_id')}
    vus, origines, nb_docs, nb_arabe = set(), [], 0, 0
    for d in docs:
        typ = d.get('type')
        if typ not in ('devis', 'facture', 'avoir'):      # seuls types de l'ancienne version
            avert.append(f"Document id={d['id']} ignoré : type inconnu « {typ} ».")
            ids_docs.discard(d['id'])
            continue
        if d.get('langue') == 'ar':
            nb_arabe += 1
        numero = (d.get('numero') or '').strip() or f"SANS-NUMERO-{d['id']}"
        if (typ, numero) in vus:
            nouveau = f"{numero}-DOUBLON-{d['id']}"
            avert.append(f"Numéro en double : {typ} « {numero} » (id={d['id']}) renommé « {nouveau} ».")
            numero = nouveau
        vus.add((typ, numero))
        dd = d_or_none(d.get('date_doc')) or d_or_none(d.get('created_at'))
        if not dd:
            dd = date.today()
            avert.append(f"{typ} {numero} : date absente, remplacée par la date du jour.")
        exercice = str(d.get('exercice') or '').strip()
        if not re.fullmatch(r'\d{4}', exercice):
            exercice = str(dd.year)
        statut = d.get('statut') or ''
        if typ == 'devis':
            statut = 'valide' if d['id'] in devis_factures else 'en_cours'
        elif statut not in ('paye', 'annule'):
            statut = 'en_cours'            # anciens « brouillon » / « valide »
        tiers_id = d.get('client_id')
        if tiers_id is not None and tiers_id not in ids_clients:
            avert.append(f"{typ} {numero} : client id={tiers_id} introuvable, document laissé sans client.")
            tiers_id = None
        x("""INSERT INTO documents (id, type, numero, seq, tiers_id, date_doc, date_echeance, exercice,
                                    statut, notes, timbre, verrouille, langue, champs_ar,
                                    created_at, updated_at)
             VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                     COALESCE(%s::timestamp, now()), COALESCE(%s::timestamp, now()))""",
          (d['id'], typ, numero, seq_de(numero, fmt), tiers_id, dd, d_or_none(d.get('date_echeance')),
           exercice, statut, d.get('notes') or '', timbre if d.get('avec_timbre') else 0,
           bool(d.get('verrouille')), 'ar' if d.get('langue') == 'ar' and typ == 'facture' else 'fr',
           d.get('champs_ar') or '{}', ts_or_none(d.get('created_at')), ts_or_none(d.get('updated_at'))))
        nb_docs += 1
        if d.get('origine_id'):
            origines.append((d['origine_id'], d['id']))
    if nb_arabe:
        avert.append(f"{nb_arabe} facture(s) étaient en arabe : elles s'impriment désormais en français, "
                     "sans les champs propres à l'ancienne version arabe (ces données restent dans la base).")
    for origine, did in origines:           # 2e passe : le document d'origine existe forcément
        if origine in ids_docs:
            x("UPDATE documents SET origine_id=%s WHERE id=%s", (origine, did))

    # ── Lignes ──
    nb_lignes = 0
    for l in table(src, 'lignes'):
        if l.get('document_id') not in ids_docs:
            continue                        # ligne orpheline (document supprimé)
        x("""INSERT INTO lignes (document_id, ordre, description, quantite, prix_unitaire, tva, remise)
             VALUES (%s,%s,%s,%s,%s,%s,%s)""",
          (l['document_id'], l.get('ordre') or 0, l.get('description') or '',
           num(l.get('quantite'), 1), num(l.get('prix_unitaire'), 0),
           num(l.get('tva'), 0, lo=0, hi=100), num(l.get('remise'), 0, lo=0, hi=100)))
        nb_lignes += 1

    # ── Exercices ──
    nb_ex = 0
    for e in table(src, 'exercices'):
        annee = str(e.get('annee') or '').strip()
        if not re.fullmatch(r'\d{4}', annee):
            avert.append(f"Exercice « {annee} » ignoré (année invalide).")
            continue
        r = x("""INSERT INTO exercices (annee, libelle, date_debut, date_fin, debut_num)
                 VALUES (%s,%s,%s,%s,%s) ON CONFLICT (annee) DO NOTHING RETURNING id""",
              (annee, e.get('libelle') or f'Exercice {annee}', d_or_none(e.get('date_debut')),
               d_or_none(e.get('date_fin')), max(1, int(num(e.get('debut_num'), 1))))).fetchone()
        nb_ex += 1 if r else 0
    x("""INSERT INTO exercices (annee, libelle)
         SELECT DISTINCT exercice, 'Exercice ' || exercice FROM documents
         ON CONFLICT (annee) DO NOTHING""")
    x("UPDATE exercices SET actif = (annee = %s)", (ex_courant,))

    # ── Règlements : une facture « payée » de l'ancienne version reçoit un règlement de reprise ──
    nb_reglements = x(A.SQL_REPRISE_REGLEMENTS).rowcount

    # ── Compteurs d'identifiants ──
    for t in ('tiers', 'documents', 'lignes', 'exercices'):
        x(f"SELECT setval(pg_get_serial_sequence('{t}', 'id'), COALESCE((SELECT MAX(id) FROM {t}), 0) + 1, false)")

    # ── Contrôle : mêmes volumes et même total HT des deux côtés ──
    src_lignes, src_ht = total_sqlite(src)
    ctl = x("""SELECT (SELECT COUNT(*) FROM tiers) AS tiers, (SELECT COUNT(*) FROM documents) AS docs,
                      (SELECT COUNT(*) FROM lignes) AS lignes,
                      (SELECT COALESCE(SUM(quantite * prix_unitaire * (1 - remise / 100)), 0) FROM lignes) AS ht
            """).fetchone()
    ignores = len(docs) - nb_docs
    print(f"Société    : {code}")
    print(f"Clients    : {len(clients)} lus, {ctl['tiers']} écrits")
    print(f"Documents  : {len(docs)} lus, {ctl['docs']} écrits" + (f" ({ignores} ignoré(s))" if ignores else ''))
    print(f"Lignes     : {src_lignes} lues, {ctl['lignes']} écrites")
    print(f"Exercices  : {nb_ex} repris")
    print(f"Règlements : {nb_reglements} créés pour les factures déjà payées")
    print(f"Total HT   : {src_ht:.3f} (SQLite)  /  {ctl['ht']:.3f} (PostgreSQL)")
    for a in avert:
        print("  ⚠ " + a)

    ok = (ctl['tiers'] == len(clients) and ctl['docs'] == nb_docs and ctl['lignes'] == nb_lignes
          and (ignores or (src_lignes == nb_lignes and abs(src_ht - ctl['ht']) < 0.01)))
    if not ok:
        pg.rollback()
        sys.exit("❌ Contrôle incohérent : migration annulée, PostgreSQL n'a pas été modifié.")
    if essai:
        pg.rollback()
        print("Simulation terminée : rien n'a été enregistré (retirez --essai pour migrer).")
    else:
        pg.commit()
        print("✅ Migration enregistrée.")
    pg.close()


if __name__ == '__main__':
    main()
