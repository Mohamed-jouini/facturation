#!/usr/bin/env python3
"""
Facturna — Achats, ventes, factures et TVA (Tunisie)
Flask + PostgreSQL

Une installation sert plusieurs sociétés : chacune a son espace (ses données, ses utilisateurs),
entièrement séparé de celui des autres. Voir « PLATEFORME » plus bas.
"""
import hashlib
import os
import re
import secrets
import shutil
import struct
import time
from datetime import date, datetime, timedelta
from urllib.parse import quote, urlencode

if __name__ == '__main__':      # « python app.py » : recharger sous le nom « app » pour y rattacher les vues
    import sys
    import app as _reel
    _reel.app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5007)), debug=False)
    sys.exit(0)

import psycopg
from flask import (Flask, abort, flash, g, has_request_context, jsonify, redirect,
                   render_template, request, session)
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.numeric import FloatLoader
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

import icones
import logo

# ─── CONFIGURATION ────────────────────────────────────────────────────────────
DATABASE_URL = os.environ.get(
    'DATABASE_URL', 'postgresql://facturna:facturna@localhost:5432/facturna')
BASE_PATH = os.environ.get('BASE_PATH', '').rstrip('/')
LOGO_DIR = os.environ.get('LOGO_DIR', '/data/logos')
APP_NAME = os.environ.get('APP_NAME', 'Facturna')
# Version en service : identifiant du dernier changement, donné à la construction par mettre-a-jour.sh.
# Visible dans la console de l'administrateur et à l'adresse /healthz.
VERSION = re.sub(r'[^A-Za-z0-9._-]', '', os.environ.get('FACTURNA_VERSION', ''))[:20] or 'dev'

app = Flask(__name__)
PRODUCTION = os.environ.get('COOKIE_SECURE', '0') == '1'
if PRODUCTION and len(os.environ.get('SECRET_KEY', '')) < 32:
    raise RuntimeError("SECRET_KEY doit être défini (32 caractères au moins) en production.")
app.secret_key = os.environ.get('SECRET_KEY') or secrets.token_hex(32)
app.config.update(
    SESSION_COOKIE_NAME='facturna_session',
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    SESSION_COOKIE_SECURE=PRODUCTION,
    PERMANENT_SESSION_LIFETIME=timedelta(hours=4),     # déconnexion après 4 h d'inactivité
    MAX_CONTENT_LENGTH=16 * 1024 * 1024,              # pièces jointes : 10 Mo par fichier
    MAX_FORM_MEMORY_SIZE=2 * 1024 * 1024,
)
SESSION_MAX = 12 * 3600                                # reconnexion obligatoire après 12 h
# Noms d'hôte acceptés (le domaine public) : tout autre en-tête Host est refusé
_hotes = [h.strip() for h in os.environ.get('TRUSTED_HOSTS', '').split(',') if h.strip()]
if _hotes:
    app.config['TRUSTED_HOSTS'] = _hotes + ['127.0.0.1', 'localhost']
# Derrière le reverse proxy (Caddy) : faire confiance à X-Forwarded-*
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
# Icônes au trait, disponibles dans toutes les pages : {{ ico('facture') }}
app.jinja_env.globals['ico'] = icones.icone

# 'icon' : nom d'une icône de icones.py (affichée par {{ ico(...) }} dans les pages)
DOC_TYPES = {
    'devis':     {'label': 'Devis', 'pluriel': 'Devis',
                  'icon': 'devis', 'sens': 'vente', 'tiers': 'client', 'signe': 0},
    'commande':  {'label': 'Bon de commande', 'pluriel': 'Commandes clients',
                  'icon': 'commande', 'sens': 'vente', 'tiers': 'client', 'signe': 0},
    'livraison': {'label': 'Bon de livraison', 'pluriel': 'Bons de livraison',
                  'icon': 'livraison', 'sens': 'vente', 'tiers': 'client', 'signe': 0},
    'facture':   {'label': 'Facture', 'pluriel': 'Factures de vente',
                  'icon': 'facture', 'sens': 'vente', 'tiers': 'client', 'signe': 1},
    'avoir':     {'label': 'Avoir', 'pluriel': 'Avoirs clients',
                  'icon': 'avoir', 'sens': 'vente', 'tiers': 'client', 'signe': -1},
    'commande_achat': {'label': 'Bon de commande fournisseur', 'pluriel': 'Commandes fournisseurs',
                       'icon': 'commande_achat', 'sens': 'achat', 'tiers': 'fournisseur', 'signe': 0},
    'achat':     {'label': "Facture d'achat", 'pluriel': "Factures d'achat",
                  'icon': 'achat', 'sens': 'achat', 'tiers': 'fournisseur', 'signe': 1},
    'avoir_achat': {'label': 'Avoir fournisseur', 'pluriel': 'Avoirs fournisseurs',
                    'icon': 'avoir_achat', 'sens': 'achat', 'tiers': 'fournisseur', 'signe': -1},
}
# Documents que nous émettons : numérotés automatiquement et imprimables
TYPES_AUTO = ('devis', 'commande', 'livraison', 'facture', 'avoir', 'commande_achat')
# Documents qui se règlent : règlements, retenue à la source, échéancier
TYPES_STATUT = ('facture', 'achat')
# Documents qui comptent pour la TVA et le chiffre d'affaires
TYPES_FISCAUX = ('facture', 'avoir', 'achat', 'avoir_achat')
# Chaîne des documents : type d'origine → types que l'on peut en tirer
TRANSFORMATIONS = {
    'devis': ('commande', 'livraison', 'facture'),
    'commande': ('livraison', 'facture'),
    'livraison': ('facture',),
    'facture': ('avoir',),
    'commande_achat': ('achat',),
    'achat': ('avoir_achat',),
}
MODES_REGLEMENT = {
    'virement': 'Virement', 'cheque': 'Chèque', 'especes': 'Espèces', 'traite': 'Traite',
    'carte': 'Carte bancaire', 'autre': 'Autre',
    'retenue': 'Retenue à la source', 'retenue_tva': 'Retenue de TVA',
}
MODES_RETENUE = ('retenue', 'retenue_tva')
# États affichés (calculés d'après les règlements, l'échéance et la chaîne des documents)
ETATS = {'en_cours': 'En cours', 'partiel': 'Partiel', 'retard': 'En retard', 'paye': 'Payé',
         'annule': 'Annulé', 'valide': 'Traité', 'emis': 'Émis'}

TIERS_TYPES = {
    'clients':      {'type': 'client', 'label': 'Client', 'pluriel': 'Clients', 'icon': 'clients'},
    'fournisseurs': {'type': 'fournisseur', 'label': 'Fournisseur', 'pluriel': 'Fournisseurs', 'icon': 'fournisseurs'},
}

NUM_FORMATS = [
    ('{prefix}-{year}-{num:04d}', 'FA-2026-0001 (4 chiffres)'),
    ('{prefix}-{year}-{num:03d}', 'FA-2026-001 (3 chiffres)'),
    ('{prefix}-{year_short}-{num:04d}', 'FA-26-0001 (année courte)'),
    ('{prefix}{year_short}{num:04d}', 'FA260001 (sans tiret)'),
    ('{prefix}{num:04d}', 'FA0001 (sans année)'),
]


# ─── BASE DE DONNÉES ──────────────────────────────────────────────────────────
SCHEMA = """
CREATE TABLE IF NOT EXISTS societe (
    id               INTEGER PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    raison_sociale   TEXT NOT NULL DEFAULT '',
    matricule_fiscal TEXT NOT NULL DEFAULT '',
    adresse          TEXT NOT NULL DEFAULT '',
    tel              TEXT NOT NULL DEFAULT '',
    email            TEXT NOT NULL DEFAULT '',
    rib              TEXT NOT NULL DEFAULT '',
    timbre           NUMERIC(10,3) NOT NULL DEFAULT 1.000,
    mention_legale   TEXT NOT NULL DEFAULT '',
    logo_url         TEXT NOT NULL DEFAULT '',
    prefix_devis     TEXT NOT NULL DEFAULT 'DEV',
    prefix_facture   TEXT NOT NULL DEFAULT 'FA',
    prefix_avoir     TEXT NOT NULL DEFAULT 'AV',
    num_format       TEXT NOT NULL DEFAULT '{prefix}-{year}-{num:04d}',
    tva_rates        TEXT NOT NULL DEFAULT '0,7,13,19',
    exercice_courant TEXT NOT NULL DEFAULT ''
);
INSERT INTO societe (id) VALUES (1) ON CONFLICT (id) DO NOTHING;

CREATE TABLE IF NOT EXISTS users (
    id            SERIAL PRIMARY KEY,
    username      TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE users ADD COLUMN IF NOT EXISTS nom   TEXT NOT NULL DEFAULT '';
ALTER TABLE users ADD COLUMN IF NOT EXISTS role  TEXT NOT NULL DEFAULT 'utilisateur';
ALTER TABLE users ADD COLUMN IF NOT EXISTS actif BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS session_ver  INTEGER NOT NULL DEFAULT 1;
ALTER TABLE users ADD COLUMN IF NOT EXISTS doit_changer BOOLEAN NOT NULL DEFAULT FALSE;

-- Journal d'audit : connexions, refus et toutes les modifications
CREATE TABLE IF NOT EXISTS journal (
    id       BIGSERIAL PRIMARY KEY,
    ts       TIMESTAMPTZ NOT NULL DEFAULT now(),
    user_id  INTEGER,
    username TEXT NOT NULL DEFAULT '',
    ip       TEXT NOT NULL DEFAULT '',
    action   TEXT NOT NULL,
    detail   TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS journal_ts_idx ON journal (ts DESC);
CREATE INDEX IF NOT EXISTS journal_action_idx ON journal (action, ts DESC);
-- Une base créée avant les rôles : le premier compte devient administrateur
UPDATE users SET role = 'admin'
 WHERE id = (SELECT MIN(id) FROM users) AND NOT EXISTS (SELECT 1 FROM users WHERE role = 'admin');

CREATE TABLE IF NOT EXISTS tiers (
    id               SERIAL PRIMARY KEY,
    type             TEXT NOT NULL DEFAULT 'client' CHECK (type IN ('client','fournisseur')),
    raison_sociale   TEXT NOT NULL DEFAULT '',
    matricule_fiscal TEXT NOT NULL DEFAULT '',
    adresse          TEXT NOT NULL DEFAULT '',
    tel              TEXT NOT NULL DEFAULT '',
    email            TEXT NOT NULL DEFAULT '',
    notes            TEXT NOT NULL DEFAULT '',
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS exercices (
    id         SERIAL PRIMARY KEY,
    annee      TEXT NOT NULL UNIQUE,
    libelle    TEXT NOT NULL DEFAULT '',
    date_debut DATE,
    date_fin   DATE,
    actif      BOOLEAN NOT NULL DEFAULT FALSE,
    debut_num  INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS documents (
    id            SERIAL PRIMARY KEY,
    type          TEXT NOT NULL CHECK (type IN ('devis','commande','livraison','facture','avoir',
                                                 'commande_achat','achat','avoir_achat')),
    numero        TEXT NOT NULL DEFAULT '',
    seq           INTEGER,
    tiers_id      INTEGER REFERENCES tiers(id) ON DELETE RESTRICT,
    date_doc      DATE NOT NULL DEFAULT CURRENT_DATE,
    date_echeance DATE,
    exercice      TEXT NOT NULL DEFAULT '',
    statut        TEXT NOT NULL DEFAULT 'en_cours',
    notes         TEXT NOT NULL DEFAULT '',
    timbre        NUMERIC(10,3) NOT NULL DEFAULT 0,
    verrouille    BOOLEAN NOT NULL DEFAULT FALSE,
    origine_id    INTEGER REFERENCES documents(id) ON DELETE SET NULL,
    -- langue, champs_ar : colonnes de l'ancienne version bilingue. L'application est en français
    -- uniquement ; elles sont conservées pour ne perdre aucune donnée reprise.
    langue        TEXT NOT NULL DEFAULT 'fr',
    champs_ar     TEXT NOT NULL DEFAULT '{}',
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS documents_type_date_idx ON documents (type, date_doc);
CREATE INDEX IF NOT EXISTS documents_tiers_idx ON documents (tiers_id);

CREATE TABLE IF NOT EXISTS lignes (
    id            SERIAL PRIMARY KEY,
    document_id   INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    ordre         INTEGER NOT NULL DEFAULT 0,
    description   TEXT NOT NULL DEFAULT '',
    quantite      NUMERIC(14,3) NOT NULL DEFAULT 1,
    prix_unitaire NUMERIC(14,3) NOT NULL DEFAULT 0,
    tva           NUMERIC(5,2)  NOT NULL DEFAULT 19,
    remise        NUMERIC(5,2)  NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS lignes_document_idx ON lignes (document_id);

-- Source unique des calculs : HT et TVA arrondis au millime, ligne par ligne
CREATE OR REPLACE VIEW v_lignes AS
SELECT l.id, l.document_id, l.ordre, l.description, l.quantite, l.prix_unitaire,
       l.tva, l.remise,
       ROUND(l.quantite * l.prix_unitaire * (1 - l.remise / 100), 3) AS ht,
       ROUND(ROUND(l.quantite * l.prix_unitaire * (1 - l.remise / 100), 3) * l.tva / 100, 3) AS mt_tva
FROM lignes l;

CREATE OR REPLACE VIEW v_totaux AS
SELECT document_id, SUM(ht) AS ht, SUM(mt_tva) AS tva, SUM(ht + mt_tva) AS ttc
FROM v_lignes GROUP BY document_id;

-- ── Bons de commande et de livraison, retenue à la source, règlements, catalogue,
--    pièces jointes, e-mails ──
CREATE TABLE IF NOT EXISTS meta (
    cle    TEXT PRIMARY KEY,
    valeur TEXT NOT NULL DEFAULT ''
);

ALTER TABLE societe ADD COLUMN IF NOT EXISTS prefix_commande       TEXT NOT NULL DEFAULT 'BC';
ALTER TABLE societe ADD COLUMN IF NOT EXISTS prefix_livraison      TEXT NOT NULL DEFAULT 'BL';
ALTER TABLE societe ADD COLUMN IF NOT EXISTS prefix_commande_achat TEXT NOT NULL DEFAULT 'BCF';
ALTER TABLE societe ADD COLUMN IF NOT EXISTS rs_rates           TEXT NOT NULL DEFAULT '0.5,1,1.5,3,5,10,15';
ALTER TABLE societe ADD COLUMN IF NOT EXISTS rs_base_timbre     BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE societe ADD COLUMN IF NOT EXISTS delai_paiement     INTEGER NOT NULL DEFAULT 30;
ALTER TABLE societe ADD COLUMN IF NOT EXISTS smtp_host          TEXT NOT NULL DEFAULT '';
ALTER TABLE societe ADD COLUMN IF NOT EXISTS smtp_port          INTEGER NOT NULL DEFAULT 587;
ALTER TABLE societe ADD COLUMN IF NOT EXISTS smtp_securite      TEXT NOT NULL DEFAULT 'starttls';
ALTER TABLE societe ADD COLUMN IF NOT EXISTS smtp_user          TEXT NOT NULL DEFAULT '';
ALTER TABLE societe ADD COLUMN IF NOT EXISTS smtp_password      TEXT NOT NULL DEFAULT '';
ALTER TABLE societe ADD COLUMN IF NOT EXISTS email_expediteur   TEXT NOT NULL DEFAULT '';
ALTER TABLE societe ADD COLUMN IF NOT EXISTS email_copie        TEXT NOT NULL DEFAULT '';
ALTER TABLE societe ADD COLUMN IF NOT EXISTS email_objet        TEXT NOT NULL DEFAULT '';
ALTER TABLE societe ADD COLUMN IF NOT EXISTS email_message      TEXT NOT NULL DEFAULT '';
ALTER TABLE societe ADD COLUMN IF NOT EXISTS relance_active     BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE societe ADD COLUMN IF NOT EXISTS relance_delai      INTEGER NOT NULL DEFAULT 7;
ALTER TABLE societe ADD COLUMN IF NOT EXISTS relance_intervalle INTEGER NOT NULL DEFAULT 15;
ALTER TABLE societe ADD COLUMN IF NOT EXISTS relance_max        INTEGER NOT NULL DEFAULT 3;
ALTER TABLE societe ADD COLUMN IF NOT EXISTS relance_objet      TEXT NOT NULL DEFAULT '';
ALTER TABLE societe ADD COLUMN IF NOT EXISTS relance_message    TEXT NOT NULL DEFAULT '';
-- Signature ajoutée à la fin de chaque e-mail : son texte, sa version mise en forme (vide : texte simple),
-- le logo de la société (avec ou sans) et sa place ('gauche' : à gauche du texte ; 'dessous')
ALTER TABLE societe ADD COLUMN IF NOT EXISTS email_signature          TEXT NOT NULL DEFAULT '';
ALTER TABLE societe ADD COLUMN IF NOT EXISTS email_signature_logo     BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE societe ADD COLUMN IF NOT EXISTS email_signature_html     TEXT NOT NULL DEFAULT '';
ALTER TABLE societe ADD COLUMN IF NOT EXISTS email_signature_position TEXT NOT NULL DEFAULT 'gauche';

-- Taux de retenue habituel du tiers (proposé sur ses factures) et refus des relances
ALTER TABLE tiers ADD COLUMN IF NOT EXISTS rs_taux      NUMERIC(5,2) NOT NULL DEFAULT 0;
ALTER TABLE tiers ADD COLUMN IF NOT EXISTS sans_relance BOOLEAN NOT NULL DEFAULT FALSE;

-- Retenue à la source prévue sur la facture : % du TTC, et % de la TVA (retenue de TVA)
ALTER TABLE documents ADD COLUMN IF NOT EXISTS rs_taux     NUMERIC(5,2) NOT NULL DEFAULT 0;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS rs_tva_taux NUMERIC(5,2) NOT NULL DEFAULT 0;

-- Règlements : argent reçu ou versé, et retenues à la source (mode 'retenue' / 'retenue_tva')
CREATE TABLE IF NOT EXISTS reglements (
    id             SERIAL PRIMARY KEY,
    document_id    INTEGER NOT NULL REFERENCES documents(id) ON DELETE RESTRICT,
    date_reglement DATE NOT NULL DEFAULT CURRENT_DATE,
    montant        NUMERIC(14,3) NOT NULL CHECK (montant > 0),
    mode           TEXT NOT NULL DEFAULT 'virement',
    reference      TEXT NOT NULL DEFAULT '',
    note           TEXT NOT NULL DEFAULT '',
    cree_par       TEXT NOT NULL DEFAULT '',
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS reglements_document_idx ON reglements (document_id);
CREATE INDEX IF NOT EXISTS reglements_date_idx ON reglements (date_reglement);

CREATE TABLE IF NOT EXISTS articles (
    id          SERIAL PRIMARY KEY,
    reference   TEXT NOT NULL DEFAULT '',
    designation TEXT NOT NULL,
    prix_vente  NUMERIC(14,3) NOT NULL DEFAULT 0,
    prix_achat  NUMERIC(14,3) NOT NULL DEFAULT 0,
    tva         NUMERIC(5,2)  NOT NULL DEFAULT 19,
    unite       TEXT NOT NULL DEFAULT '',
    actif       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Pièces jointes (facture du fournisseur numérisée…) : dans la base, donc dans les sauvegardes
CREATE TABLE IF NOT EXISTS pieces (
    id          SERIAL PRIMARY KEY,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    nom         TEXT NOT NULL,
    mime        TEXT NOT NULL,
    taille      INTEGER NOT NULL,
    contenu     BYTEA NOT NULL,
    ajoute_par  TEXT NOT NULL DEFAULT '',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS pieces_document_idx ON pieces (document_id);

-- Factures d'achat scannées (PDF, image, photo). Le fichier reçu attend ici d'être vérifié : le texte que la
-- lecture y a trouvé sert à préremplir le formulaire d'achat. Une fois la facture enregistrée, le fichier devient
-- sa pièce jointe (table pieces) et document_id dit laquelle : le même scan ne crée jamais deux factures.
--   etat : 'recu' (pas encore lu), 'lu', 'illisible' ; moyen : 'pdf' (texte du PDF) ou 'image' (caractères reconnus)
CREATE TABLE IF NOT EXISTS scans (
    id          SERIAL PRIMARY KEY,
    nom         TEXT NOT NULL,
    mime        TEXT NOT NULL,
    taille      INTEGER NOT NULL,
    contenu     BYTEA NOT NULL,
    pages       INTEGER NOT NULL DEFAULT 1,
    etat        TEXT NOT NULL DEFAULT 'recu',
    moyen       TEXT NOT NULL DEFAULT '',
    texte       TEXT NOT NULL DEFAULT '',
    remarque    TEXT NOT NULL DEFAULT '',
    document_id INTEGER REFERENCES documents(id) ON DELETE CASCADE,
    ajoute_par  TEXT NOT NULL DEFAULT '',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS scans_document_idx ON scans (document_id);

-- Historique des e-mails : envois de documents, relances d'impayés, essais
CREATE TABLE IF NOT EXISTS envois (
    id           SERIAL PRIMARY KEY,
    document_id  INTEGER REFERENCES documents(id) ON DELETE CASCADE,
    genre        TEXT NOT NULL DEFAULT 'document',
    destinataire TEXT NOT NULL,
    objet        TEXT NOT NULL DEFAULT '',
    ok           BOOLEAN NOT NULL DEFAULT TRUE,
    erreur       TEXT NOT NULL DEFAULT '',
    envoye_par   TEXT NOT NULL DEFAULT '',
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS envois_document_idx ON envois (document_id);

-- Ce qui est déjà réglé sur chaque document, dont les retenues à la source
CREATE OR REPLACE VIEW v_regle AS
SELECT document_id,
       SUM(montant) AS regle,
       COALESCE(SUM(montant) FILTER (WHERE mode = 'retenue'), 0) AS rs_faite,
       COALESCE(SUM(montant) FILTER (WHERE mode = 'retenue_tva'), 0) AS rs_tva_faite,
       MAX(date_reglement) AS dernier_reglement
FROM reglements GROUP BY document_id;

-- Avoirs créés à partir d'une facture : ils diminuent ce qui reste dû sur cette facture
CREATE OR REPLACE VIEW v_avoirs_lies AS
SELECT a.origine_id AS document_id,
       SUM(COALESCE(v.ttc, 0) + a.timbre) AS net,
       SUM(COALESCE(v.ttc, 0)) AS ttc,
       SUM(COALESCE(v.tva, 0)) AS tva,
       SUM(a.timbre) AS timbre
FROM documents a LEFT JOIN v_totaux v ON v.document_id = a.id
WHERE a.type IN ('avoir', 'avoir_achat') AND a.statut <> 'annule' AND a.origine_id IS NOT NULL
GROUP BY a.origine_id;
"""

# Un document marqué « payé » avant l'arrivée des règlements reçoit un règlement de reprise
SQL_REPRISE_REGLEMENTS = """
INSERT INTO reglements (document_id, date_reglement, montant, mode, note, cree_par)
SELECT d.id, d.date_doc, COALESCE(v.ttc, 0) + d.timbre, 'autre',
       'Reprise : document déjà marqué payé', 'reprise'
FROM documents d LEFT JOIN v_totaux v ON v.document_id = d.id
WHERE d.type IN ('facture', 'achat') AND d.statut = 'paye'
  AND COALESCE(v.ttc, 0) + d.timbre > 0
  AND NOT EXISTS (SELECT 1 FROM reglements r WHERE r.document_id = d.id)
"""


def _liste_sql(valeurs):
    return ', '.join(f"'{v}'" for v in valeurs)


# Mises à niveau exécutées une seule fois (la version atteinte est notée dans la table meta)
MIGRATIONS = {
    2: f"""
ALTER TABLE documents DROP CONSTRAINT IF EXISTS documents_type_check;
ALTER TABLE documents ADD CONSTRAINT documents_type_check
    CHECK (type IN ({_liste_sql(DOC_TYPES)}));
DROP INDEX IF EXISTS documents_numero_vente_uq;
CREATE UNIQUE INDEX IF NOT EXISTS documents_numero_auto_uq
    ON documents (type, numero) WHERE type IN ({_liste_sql(TYPES_AUTO)});
{SQL_REPRISE_REGLEMENTS};
""",
}


# Entretien courant, exécuté à chaque démarrage dans l'espace de chaque société
SQL_ENTRETIEN = "DELETE FROM journal WHERE ts < now() - INTERVAL '400 days'"
# Empreinte du schéma : un espace déjà à jour n'est pas retouché au démarrage
SIGNATURE = hashlib.sha256((SCHEMA + repr(sorted(MIGRATIONS.items()))).encode()).hexdigest()[:16]


# ─── PLATEFORME : une installation, plusieurs sociétés ────────────────────────
# Chaque société cliente a son propre schéma PostgreSQL « soc_<code> » : ses tables, sa numérotation,
# ses utilisateurs, son journal. Le schéma « public » ne contient que le registre des sociétés et les
# comptes de la plateforme. Une connexion ouverte pour une société ne voit QUE les tables de celle-ci.
RE_CODE = re.compile(r'[a-z][a-z0-9]{1,19}')           # code d'une société : 2 à 20 caractères
PREFIXE_SCHEMA = 'soc_'
RE_SCHEMA = re.compile(r'soc_[a-z][a-z0-9]{1,19}')
MSG_CODE = ("Le code société doit faire 2 à 20 caractères : lettres minuscules et chiffres, "
            "en commençant par une lettre.")
RE_IDENTIFIANT = re.compile(r'[A-Za-z0-9._@-]{3,40}')
MSG_IDENTIFIANT = "L'identifiant doit faire 3 à 40 caractères (lettres, chiffres, . _ - @)."
# Tables et vues propres à une société (dans cet ordre, les vues se suppriment sans erreur)
TABLES_SOCIETE = ('societe', 'users', 'journal', 'tiers', 'exercices', 'documents', 'lignes', 'meta',
                  'reglements', 'articles', 'pieces', 'envois', 'scans')
VUES_SOCIETE = ('v_avoirs_lies', 'v_regle', 'v_totaux', 'v_lignes')

SCHEMA_PLATEFORME = """
-- Registre des sociétés : une ligne par espace (schéma « soc_<code> »)
CREATE TABLE IF NOT EXISTS public.espaces (
    id         SERIAL PRIMARY KEY,
    code       TEXT NOT NULL UNIQUE CHECK (code ~ '^[a-z][a-z0-9]{1,19}$'),
    nom        TEXT NOT NULL DEFAULT '',
    actif      BOOLEAN NOT NULL DEFAULT TRUE,
    note       TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Comptes de la plateforme (l'hébergeur) : ils gèrent les sociétés, pas leurs factures
CREATE TABLE IF NOT EXISTS public.plateforme_users (
    id            SERIAL PRIMARY KEY,
    username      TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    nom           TEXT NOT NULL DEFAULT '',
    actif         BOOLEAN NOT NULL DEFAULT TRUE,
    session_ver   INTEGER NOT NULL DEFAULT 1,
    doit_changer  BOOLEAN NOT NULL DEFAULT FALSE,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.plateforme_journal (
    id       BIGSERIAL PRIMARY KEY,
    ts       TIMESTAMPTZ NOT NULL DEFAULT now(),
    username TEXT NOT NULL DEFAULT '',
    ip       TEXT NOT NULL DEFAULT '',
    espace   TEXT NOT NULL DEFAULT '',
    action   TEXT NOT NULL,
    detail   TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS plateforme_journal_ts_idx ON public.plateforme_journal (ts DESC);
DELETE FROM public.plateforme_journal WHERE ts < now() - INTERVAL '400 days';

-- Connexions échouées, toutes sociétés confondues : sert au blocage par adresse et par compte
CREATE TABLE IF NOT EXISTS public.tentatives (
    id       BIGSERIAL PRIMARY KEY,
    ts       TIMESTAMPTZ NOT NULL DEFAULT now(),
    espace   TEXT NOT NULL DEFAULT '',
    username TEXT NOT NULL DEFAULT '',
    ip       TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS tentatives_ts_idx ON public.tentatives (ts);
DELETE FROM public.tentatives WHERE ts < now() - INTERVAL '2 days';
"""


def connect(schema=None):
    """Ouvre une connexion à PostgreSQL.

    `schema` est l'espace d'une société : la connexion ne voit alors que les tables de cette société,
    pour toute sa durée. Sans schéma, seules les tables de la plateforme (« public ») sont visibles.
    """
    if schema is not None and not RE_SCHEMA.fullmatch(schema):
        raise ValueError(f'Espace invalide : {schema!r}')
    conn = psycopg.connect(DATABASE_URL, row_factory=dict_row,
                           options=f"-c search_path={schema or 'public'}")
    # Les NUMERIC sont lus en float : les arrondis sont déjà faits par PostgreSQL
    conn.adapters.register_loader('numeric', FloatLoader)
    return conn


def db():
    """Connexion de la requête en cours, ouverte sur l'espace de la société connectée (g.schema)."""
    if 'db' not in g:
        g.db = connect(g.get('schema'))
    return g.db


def ouvrir_espace(code):
    """Rattache la requête en cours à l'espace d'une société et renvoie sa fiche du registre.

    Renvoie None si le code est mal formé ou inconnu, ou si les données de la société sont absentes.
    À appeler avant toute lecture : la connexion de la requête s'ouvre sur cet espace, et lui seul.
    """
    code = str(code or '')
    g.espace = None
    if not RE_CODE.fullmatch(code):
        return None
    if 'db' in g:
        raise RuntimeError("ouvrir_espace() doit précéder toute lecture de la base")
    g.schema = PREFIXE_SCHEMA + code
    esp = one("""SELECT e.id, e.code, e.nom, e.actif,
                        EXISTS (SELECT 1 FROM pg_namespace n WHERE n.nspname = %s) AS pret
                 FROM public.espaces e WHERE e.code = %s""", (g.schema, code))
    if esp and esp['pret']:
        g.espace = esp
    return g.espace


def dossier_logos(code=None):
    """Dossier des logos d'une société (par défaut : celle de la requête en cours)."""
    code = code or g.espace['code']
    if not RE_CODE.fullmatch(code):
        raise ValueError(f'Code société invalide : {code!r}')
    return os.path.join(LOGO_DIR, code)


# Adresse d'un logo importé, telle qu'elle est notée dans les paramètres : /logo/logo.png?v=1797902650p
#   v     change à chaque import, pour que le navigateur recharge l'image ;
#   p     (lettre finale) : logo « préparé » — recadré au plus près de son dessin et lisible sur fond sombre.
# Seul un logo préparé est repris en bas des documents : non recadré, il n'y serait qu'un point illisible.
RE_LOGO = re.compile(re.escape(BASE_PATH) + r'/logo/(?P<fichier>logo\.(?P<ext>png|jpg|gif|webp))(\?v=\d+(?P<pret>p)?)?')


def adresse_logo(fichier, pret):
    return f"{BASE_PATH}/logo/{fichier}?v={int(time.time())}{'p' if pret else ''}"


def logo_pret(adresse):
    """Vrai si l'adresse est celle d'un logo importé et préparé."""
    m = RE_LOGO.fullmatch(adresse or '')
    return bool(m and m.group('pret'))


def preparer_fichier_logo(dossier, fichier):
    """Prépare sur place le fichier du logo d'une société (voir logo.py) : marges retirées, logo foncé passé en clair.
    Renvoie True si le fichier est maintenant prêt, False s'il n'a pas pu être traité (autre format que PNG, fichier
    illisible) : il reste alors tel quel. L'image d'origine est gardée à côté, hors d'atteinte du site."""
    if not fichier.endswith('.png'):
        return False
    chemin = os.path.join(dossier, fichier)
    try:
        with open(chemin, 'rb') as f:
            donnees = f.read()
        constat = logo.preparer(donnees)
        if constat['png']:
            with open(os.path.join(dossier, 'logo-origine.png'), 'wb') as f:
                f.write(donnees)
            with open(chemin + '.tmp', 'wb') as f:        # écrit à côté puis mis en place d'un coup : jamais de logo à moitié écrit
                f.write(constat['png'])
            os.replace(chemin + '.tmp', chemin)
        return True
    except Exception:          # fichier illisible, variante de PNG inattendue, disque plein… : le logo reste tel quel
        return False


def taille_png(donnees):
    """(largeur, hauteur) d'un fichier PNG, lues dans son en-tête ; None si ce n'en est pas un."""
    if donnees[:8] != logo.SIGNATURE or len(donnees) < 24 or donnees[12:16] != b'IHDR':
        return None
    return struct.unpack('>II', donnees[16:24])


def logo_courriel():
    """Logo de la signature des e-mails : (octets PNG, largeur, hauteur), ou None si la société n'a pas de logo importé
    en PNG ou s'il n'a pas pu être lu.

    Gardé à côté du logo (logo-courriel.png). La page Paramètres l'envoie tout prêt avec le logo ; sinon (logo importé
    avant cette version, ou navigateur qui n'a pas su le préparer) il est fabriqué ici au premier besoin
    (logo.pour_courriel), de préférence à partir de l'image d'origine gardée lors du même import : elle a les
    couleurs du logo, avant son passage en clair pour l'olive des documents."""
    m = RE_LOGO.fullmatch(get_societe()['logo_url'] or '')
    if not m or m.group('ext') != 'png':
        return None
    dossier = dossier_logos()
    chemin = os.path.join(dossier, m.group('fichier'))
    cache, origine = os.path.join(dossier, 'logo-courriel.png'), os.path.join(dossier, 'logo-origine.png')
    try:
        date_logo = os.path.getmtime(chemin)
        if os.path.exists(cache) and os.path.getmtime(cache) >= date_logo - 1:
            with open(cache, 'rb') as f:
                donnees = f.read()
            if taille_png(donnees):
                return (donnees, *taille_png(donnees))
        source = origine if os.path.exists(origine) and abs(os.path.getmtime(origine) - date_logo) < 60 else chemin
        with open(source, 'rb') as f:
            png, largeur, hauteur = logo.pour_courriel(f.read())
        provisoire = f'{cache}.{os.getpid()}.tmp'       # écrit à côté puis mis en place d'un coup
        with open(provisoire, 'wb') as f:
            f.write(png)
        os.replace(provisoire, cache)
        return png, largeur, hauteur
    except Exception:          # fichier illisible, disque plein… : l'e-mail part sans logo
        return None


def q(sql, params=()):
    return db().execute(sql, params)


def one(sql, params=()):
    return q(sql, params).fetchone()


def rows(sql, params=()):
    return q(sql, params).fetchall()


@app.after_request
def _commit(resp):
    conn = g.get('db')
    if conn is not None and resp.status_code < 500:
        conn.commit()
    return resp


@app.teardown_request
def _close(exc):
    conn = g.pop('db', None)
    if conn is not None:
        conn.rollback()          # sans effet si déjà validé
        conn.close()


def _vers_espace(conn, schema):
    """Dirige la transaction en cours (et elle seule) vers les tables d'une société."""
    conn.execute(sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema)))


def _installer_tables(conn):
    """Crée ou met à niveau les tables de l'espace visé par la transaction en cours (idempotent)."""
    meta = {}
    if conn.execute("SELECT to_regclass('meta') IS NOT NULL AS ok").fetchone()['ok']:
        meta = {r['cle']: r['valeur'] for r in conn.execute("SELECT cle, valeur FROM meta").fetchall()}
    version = int(meta.get('schema', 1))
    if meta.get('signature') != SIGNATURE or version != max(MIGRATIONS):
        conn.execute(SCHEMA)
        for n in sorted(MIGRATIONS):
            if n > version:
                conn.execute(MIGRATIONS[n])
        for cle, valeur in (('schema', str(max(MIGRATIONS))), ('signature', SIGNATURE)):
            conn.execute("""INSERT INTO meta (cle, valeur) VALUES (%s, %s)
                            ON CONFLICT (cle) DO UPDATE SET valeur = EXCLUDED.valeur""", (cle, valeur))
    conn.execute(SQL_ENTRETIEN)


def _code_libre(conn, souhait):
    """Premier code société libre à partir du code souhaité (principal, principal2…)."""
    code, n = souhait, 1
    while conn.execute("""SELECT 1 AS x FROM public.espaces WHERE code = %s
                          UNION ALL SELECT 1 FROM pg_namespace WHERE nspname = %s""",
                       (code, PREFIXE_SCHEMA + code)).fetchone():
        n += 1
        code = f'{souhait[:17]}{n}'
    return code


def _adopter_base_unique(conn):
    """Base d'avant les espaces (une seule société, tables dans « public ») : ses tables sont
    déplacées telles quelles dans l'espace d'une première société. Rien n'est copié ni supprimé."""
    presentes = [t for t in TABLES_SOCIETE
                 if conn.execute("SELECT to_regclass(%s) IS NOT NULL AS ok",
                                 ('public.' + t,)).fetchone()['ok']]
    if not presentes:
        return None
    souhait = os.environ.get('SOCIETE_CODE', '').strip().lower()
    code = _code_libre(conn, souhait if RE_CODE.fullmatch(souhait) else 'principal')
    schema = PREFIXE_SCHEMA + code
    nom = ''
    if 'societe' in presentes:
        ligne = conn.execute("SELECT raison_sociale FROM public.societe LIMIT 1").fetchone()
        nom = (ligne['raison_sociale'] if ligne else '') or ''
    conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    for vue in VUES_SOCIETE:                 # recréées ensuite dans l'espace de la société
        conn.execute(sql.SQL("DROP VIEW IF EXISTS public.{}").format(sql.Identifier(vue)))
    for table in presentes:                  # index, contraintes et compteurs suivent la table
        conn.execute(sql.SQL("ALTER TABLE public.{} SET SCHEMA {}").format(
            sql.Identifier(table), sql.Identifier(schema)))
    conn.execute("INSERT INTO public.espaces (code, nom) VALUES (%s, %s)",
                 (code, nom.strip()[:120] or 'Société principale'))
    try:                                     # le logo suit la société dans son propre dossier
        for fichier in os.listdir(LOGO_DIR):
            if re.fullmatch(r'logo\.(png|jpg|gif|webp)', fichier):
                os.makedirs(os.path.join(LOGO_DIR, code), exist_ok=True)
                os.replace(os.path.join(LOGO_DIR, fichier), os.path.join(LOGO_DIR, code, fichier))
    except OSError:
        pass
    print(f"[facturna] Base existante reprise dans l'espace de la société « {code} » : "
          f"ce code est à saisir à la connexion.", flush=True)
    return code


def init_db():
    """Crée les tables de la plateforme, met à niveau l'espace de chaque société (idempotent)
    et crée le compte initial de la plateforme."""
    last = None
    for _ in range(30):
        try:
            conn = connect()
            break
        except psycopg.OperationalError as e:      # PostgreSQL pas encore prêt
            last = e
            time.sleep(2)
    else:
        raise last
    try:
        # Verrou : un seul worker gunicorn initialise à la fois
        conn.execute("SELECT pg_advisory_lock(871234)")
        conn.execute(SCHEMA_PLATEFORME)
        _adopter_base_unique(conn)
        if not conn.execute("SELECT 1 FROM public.plateforme_users LIMIT 1").fetchone():
            user = os.environ.get('ADMIN_USER', 'admin')
            pwd = os.environ.get('ADMIN_PASSWORD')
            if not pwd:
                pwd = secrets.token_urlsafe(12)
                print(f"[facturna] Compte initial de la plateforme créé — utilisateur: {user}  "
                      f"mot de passe: {pwd}", flush=True)
            # Le mot de passe initial figure dans .env : changement imposé à la 1re connexion
            conn.execute("INSERT INTO public.plateforme_users (username, nom, password_hash, doit_changer) "
                         "VALUES (%s, 'Administrateur de la plateforme', %s, TRUE)",
                         (user, generate_password_hash(pwd)))
        conn.commit()
        for esp in conn.execute("""SELECT e.code, EXISTS (SELECT 1 FROM pg_namespace n
                                                          WHERE n.nspname = 'soc_' || e.code) AS pret
                                   FROM public.espaces e ORDER BY e.id""").fetchall():
            if not esp['pret']:
                print(f"[facturna] ATTENTION : la société « {esp['code']} » est inscrite au registre "
                      f"mais ses données sont absentes de la base.", flush=True)
                continue
            _vers_espace(conn, PREFIXE_SCHEMA + esp['code'])
            _installer_tables(conn)
            conn.commit()                    # une société après l'autre
            _reprendre_logo(conn, esp['code'])
    finally:
        conn.close()


def _reprendre_logo(conn, code):
    """Logo importé avant que le logiciel ne sache le préparer (adresse sans la marque « p ») : préparé une fois,
    au démarrage. Un échec laisse le logo tel quel et n'empêche jamais le démarrage."""
    try:
        _vers_espace(conn, PREFIXE_SCHEMA + code)
        ligne = conn.execute("SELECT logo_url FROM societe WHERE id = 1").fetchone()
        m = RE_LOGO.fullmatch((ligne['logo_url'] if ligne else '') or '')
        if m and not m.group('pret') and preparer_fichier_logo(dossier_logos(code), m.group('fichier')):
            conn.execute("UPDATE societe SET logo_url = %s WHERE id = 1", (adresse_logo(m.group('fichier'), True),))
            print(f"[facturna] Logo de la société « {code} » préparé pour les documents "
                  f"(recadré, lisible sur fond sombre).", flush=True)
        conn.commit()
    except Exception as e:
        conn.rollback()
        print(f"[facturna] Logo de la société « {code} » laissé tel quel : {e}", flush=True)


def creer_espace(code, nom, admin_user, admin_pwd, admin_nom='Administrateur'):
    """Crée l'espace d'une société : son schéma, ses tables et son premier administrateur.

    Tout se fait dans une seule transaction : l'espace existe entièrement, ou pas du tout.
    Le mot de passe est provisoire (changement imposé à la première connexion).
    Lève ValueError, avec un message à afficher, si une valeur est refusée.
    """
    code = (code or '').strip().lower()
    nom = (nom or '').strip()[:120]
    admin_user = (admin_user or '').strip()
    if not RE_CODE.fullmatch(code):
        raise ValueError(MSG_CODE)
    if not nom:
        raise ValueError('Le nom de la société est obligatoire.')
    if not RE_IDENTIFIANT.fullmatch(admin_user):
        raise ValueError(MSG_IDENTIFIANT)
    schema = PREFIXE_SCHEMA + code
    with connect() as conn:                  # validé à la sortie du bloc, annulé en cas d'erreur
        conn.execute("SELECT pg_advisory_xact_lock(871234)")
        if conn.execute("SELECT 1 AS x FROM public.espaces WHERE code = %s", (code,)).fetchone():
            raise ValueError(f"Le code « {code} » est déjà utilisé par une autre société.")
        if conn.execute("SELECT 1 AS x FROM pg_namespace WHERE nspname = %s", (schema,)).fetchone():
            raise ValueError(f"Des données existent déjà sous le code « {code} » : choisissez-en un autre.")
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        eid = conn.execute("INSERT INTO public.espaces (code, nom) VALUES (%s, %s) RETURNING id",
                           (code, nom)).fetchone()['id']
        _vers_espace(conn, schema)
        _installer_tables(conn)
        conn.execute("UPDATE societe SET raison_sociale = %s WHERE id = 1", (nom,))
        conn.execute("INSERT INTO users (username, nom, role, password_hash, doit_changer) "
                     "VALUES (%s, %s, 'admin', %s, TRUE)",
                     (admin_user, (admin_nom or '').strip()[:80], generate_password_hash(admin_pwd)))
    return eid


def supprimer_espace(code):
    """Supprime DÉFINITIVEMENT l'espace d'une société : toutes ses données et ses logos."""
    if not RE_CODE.fullmatch(code or ''):
        raise ValueError(MSG_CODE)
    with connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(871234)")
        conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
            sql.Identifier(PREFIXE_SCHEMA + code)))
        conn.execute("DELETE FROM public.espaces WHERE code = %s", (code,))
    shutil.rmtree(dossier_logos(code), ignore_errors=True)


# ─── OUTILS ───────────────────────────────────────────────────────────────────
def to_num(val, default=0.0, lo=None, hi=None):
    try:
        x = float(str(val).replace(',', '.').replace(' ', ''))
        if x != x or x in (float('inf'), float('-inf')):
            raise ValueError
    except (TypeError, ValueError):
        x = default
    if lo is not None:
        x = max(lo, x)
    if hi is not None:
        x = min(hi, x)
    return x


def to_date(val):
    try:
        return datetime.strptime((val or '').strip(), '%Y-%m-%d').date()
    except ValueError:
        return None


def to_exercice(val, fallback):
    val = (val or '').strip()
    return val if re.fullmatch(r'\d{4}', val) else str(fallback)


def go(path):
    return redirect(f"{BASE_PATH}{path}")


def get_societe():
    """Paramètres de la société. Le mot de passe d'envoi des e-mails n'est jamais exposé aux pages."""
    if 'societe' not in g:
        soc = one("SELECT * FROM societe WHERE id=1")
        g.smtp_secret = soc.pop('smtp_password', '')
        soc['smtp_password_defini'] = bool(g.smtp_secret)
        g.societe = soc
    return g.societe


def config_smtp():
    """Réglages d'envoi des e-mails, mot de passe compris (réservé au module d'envoi)."""
    soc = get_societe()
    return {'host': soc['smtp_host'], 'port': soc['smtp_port'], 'securite': soc['smtp_securite'],
            'user': soc['smtp_user'], 'password': g.get('smtp_secret', ''),
            'expediteur': soc['email_expediteur'] or soc['email'],
            'nom': soc['raison_sociale'] or APP_NAME, 'repondre_a': soc['email']}


def _liste_taux(texte, defaut):
    try:
        vals = sorted({float(x.strip().replace(',', '.'))
                       for x in (texte or '').replace(';', ',').split(',') if x.strip()})
    except ValueError:
        return defaut
    vals = [v for v in vals if 0 <= v <= 100]
    return [int(v) if v == int(v) else v for v in vals] or defaut


def get_tva_options():
    return _liste_taux(get_societe()['tva_rates'], [0, 7, 13, 19])


def get_rs_options():
    """Taux de retenue à la source proposés (réglables dans Paramètres)."""
    return [t for t in _liste_taux(get_societe()['rs_rates'], [0.5, 1, 1.5, 3, 5, 10, 15]) if t > 0]


def exercice_courant():
    return get_societe()['exercice_courant'] or str(date.today().year)


@app.template_filter('date_fr')
def date_fr(value):
    """YYYY-MM-DD (texte ou date) → DD/MM/YYYY."""
    if not value:
        return ''
    parts = str(value)[:10].split('-')
    return f"{parts[2]}/{parts[1]}/{parts[0]}" if len(parts) == 3 else str(value)


@app.template_filter('tnd')
def tnd(value):
    """1234.5 → '1 234.500'."""
    return f"{float(value or 0):,.3f}".replace(',', ' ')


@app.template_filter('nb')
def nb(value):
    """Quantité ou taux sans zéros inutiles : 2.0 → 2, 1.5 → 1.5."""
    v = float(value or 0)
    return str(int(v)) if v == int(v) else f"{v:.3f}".rstrip('0')


@app.context_processor
def inject_globals():
    u = g.get('user')
    return {'BASE': BASE_PATH, 'APP_NAME': APP_NAME, 'VERSION': VERSION, 'DOC_TYPES': DOC_TYPES, 'ETATS': ETATS,
            'TYPES_AUTO': TYPES_AUTO, 'TYPES_STATUT': TYPES_STATUT, 'TYPES_FISCAUX': TYPES_FISCAUX,
            'TRANSFORMATIONS': TRANSFORMATIONS, 'MODES_REGLEMENT': MODES_REGLEMENT,
            'MODES_RETENUE': MODES_RETENUE,
            'today': date.today().isoformat(), 'aujourdhui': date.today(),
            'user': u, 'ROLES': ROLES,
            'espace': g.get('espace'), 'pf_user': g.get('pf_user'),
            'current_user': u['username'] if u else None,
            'is_admin': bool(u) and u['role'] == 'admin',
            'lecture_seule': bool(u) and u['role'] == 'lecture'}


@app.errorhandler(413)
def trop_volumineux(e):
    flash('Envoi trop volumineux : 16 Mo au maximum, 10 Mo par fichier.', 'error')
    m = re.match(r'^https?://([^/]+)(/.*)$', request.referrer or '')
    return redirect(m.group(2) if m and m.group(1).lower() == request.host.lower() else BASE_PATH + '/')


# ─── FICHE INTROUVABLE ────────────────────────────────────────────────────────
# Le cas courant : on supprime une fiche, puis on revient en arrière avec la flèche du navigateur. Les pages n'étant
# jamais gardées par le navigateur (Cache-Control: no-store), il redemande alors au serveur la fiche supprimée.
SUPPRESSIONS_RETENUES = 6
# Liste où l'on propose de retourner, d'après le début de l'adresse introuvable (pour un document, le genre —
# facture, devis, bon… — n'est plus connu : le menu, toujours affiché, mène à chaque liste)
LISTES_PROCHES = {'clients': ('/clients', 'Clients'), 'fournisseurs': ('/fournisseurs', 'Fournisseurs'),
                  'articles': ('/articles', 'Articles'), 'reglements': ('/echeancier', 'Échéancier'),
                  'plateforme': ('/plateforme', 'Sociétés')}


def noter_suppression(adresse, liste, nom):
    """Retient, dans la session, qu'une fiche vient d'être supprimée : le début de ses adresses (« /documents/17 »),
    la liste où elle figurait et son nom. Si l'utilisateur y revient, il est ramené à cette liste avec un mot
    d'explication (voir introuvable). Seules les dernières suppressions sont retenues."""
    retenues = [s for s in session.get('supprimes', []) if s[0] != adresse][-(SUPPRESSIONS_RETENUES - 1):]
    session['supprimes'] = retenues + [[adresse, liste, nom[:70]]]


def oublier_suppression(adresse):
    """Une fiche existe de nouveau à cette adresse (le code d'une société supprimée peut resservir) : elle n'est
    plus tenue pour supprimée. Les documents, tiers et articles, eux, ne reprennent jamais un ancien numéro."""
    if any(s[0] == adresse for s in session.get('supprimes', [])):
        session['supprimes'] = [s for s in session['supprimes'] if s[0] != adresse]


@app.errorhandler(404)
def introuvable(e):
    """Adresse qui ne mène à rien.

    - Fiche que l'utilisateur vient de supprimer — il y revient par la flèche « Précédent » du navigateur, ou depuis
      un onglet resté ouvert : retour à la liste où elle figurait, avec un mot d'explication.
    - Autre adresse, pour une personne connectée : une page du logiciel, en français, qui dit où aller (toujours
      avec le code 404) — jamais la page brute du serveur, en anglais.
    - Fichiers (logo, images du logiciel) et appels de données : la réponse ordinaire, sans page.
    """
    chemin = request.path
    if chemin.startswith(('/api/', '/static/', '/logo/')):
        return e
    for adresse, liste, nom in reversed(session.get('supprimes', [])):
        if chemin == adresse or chemin.startswith(adresse + '/'):
            # Une simple visite (flèche « Précédent ») : un avertissement ; une action tentée sur la fiche : un refus,
            # qui s'inscrit au journal (app.auditer)
            if request.method in ('GET', 'HEAD'):
                flash(f'{nom} : cette fiche a été supprimée. Vous voici de retour à la liste.', 'warning')
            else:
                flash(f'{nom} : cette fiche a déjà été supprimée.', 'error')
            return go(liste)
    if not (g.get('user') or g.get('pf_user')):
        return e
    console = bool(g.get('pf_user'))
    proche = LISTES_PROCHES['plateforme'] if console else LISTES_PROCHES.get(chemin.strip('/').split('/')[0])
    return render_template('introuvable.html', proche=proche, console=console), 404


# ─── SÉCURITÉ : connexion, sessions, CSRF, rôles, journal ──────────────────────
PUBLIC_ENDPOINTS = {'login', 'static', 'healthz', 'pf_login'}
# Console de la plateforme : pages accessibles tant que le mot de passe provisoire n'est pas changé
PF_LIBRES = {'pf_logout', 'pf_compte', 'pf_mot_de_passe'}
COOKIE_SOCIETE = 'facturna_societe'      # dernier code société saisi, proposé à la connexion suivante
MARQUE_PLATEFORME = '*'                  # repère des tentatives de connexion à la console
ROLES = {
    'admin':       'Administrateur — tout, y compris paramètres, utilisateurs et déverrouillage des factures',
    'utilisateur': 'Utilisateur — ventes, achats, clients, fournisseurs, TVA',
    'lecture':     'Lecture seule — consultation et impression uniquement',
}
# Réservé aux administrateurs
ADMIN_ENDPOINTS = {'parametres', 'upload_logo', 'exercices', 'exercice_new', 'exercice_activer',
                   'exercice_edit', 'exercice_delete', 'utilisateurs', 'utilisateur_new',
                   'utilisateur_edit', 'utilisateur_password', 'utilisateur_delete',
                   'journal_audit', 'parametres_email', 'parametres_signature', 'email_test', 'relances_executer'}
# Actions autorisées même en lecture seule ou tant que le mot de passe doit être changé
LIBRE_ENDPOINTS = {'logout', 'compte', 'changer_mot_de_passe'}

# Blocage des tentatives de connexion (fenêtre glissante, partagée entre tous les workers)
FENETRE_MIN = 15
MAX_ECHECS_COMPTE_IP = 5      # même identifiant depuis la même adresse
MAX_ECHECS_IP = 20            # une adresse, tous identifiants confondus
MAX_ECHECS_COMPTE = 30        # un identifiant, toutes adresses confondues
# Vérifié quand l'identifiant n'existe pas : même temps de réponse qu'un vrai compte
_HASH_LEURRE = generate_password_hash(secrets.token_hex(16))

CSP = ("default-src 'self'; img-src 'self' data: https:; style-src 'self' 'unsafe-inline'; "
       "script-src 'self' 'unsafe-inline'; font-src 'self'; connect-src 'self'; object-src 'none'; "
       "base-uri 'self'; form-action 'self'; frame-ancestors 'none'")


def journal(action, detail='', username=None, user_id=None):
    """Ajoute une ligne au journal d'audit (jamais de mot de passe ni de contenu de formulaire)."""
    u = g.get('user') or {}
    ip = (request.remote_addr or '') if has_request_context() else 'automate'
    q("INSERT INTO journal (user_id, username, ip, action, detail) VALUES (%s,%s,%s,%s,%s)",
      (user_id or u.get('id'), (username if username is not None else u.get('username', ''))[:60],
       ip[:60], action[:60], str(detail)[:300]))


def journal_pf(action, detail='', username=None, espace=''):
    """Journal de la plateforme : gestion des sociétés, accès à la console, codes société inconnus."""
    u = g.get('pf_user') or {}
    ip = (request.remote_addr or '') if has_request_context() else 'automate'
    q("""INSERT INTO public.plateforme_journal (username, ip, espace, action, detail)
         VALUES (%s,%s,%s,%s,%s)""",
      ((username if username is not None else u.get('username', ''))[:60], ip[:60],
       str(espace)[:20], action[:60], str(detail)[:300]))


def mdp_erreur(pwd, confirmation, username=''):
    """Politique de mot de passe ; renvoie un message d'erreur ou None."""
    if len(pwd) < 10:
        return 'Le mot de passe doit contenir au moins 10 caractères.'
    if len(pwd) > 200:
        return 'Le mot de passe est trop long.'
    if not re.search(r'[A-Za-z]', pwd) or not re.search(r'\d', pwd):
        return 'Le mot de passe doit contenir au moins une lettre et un chiffre.'
    if username and username.lower() in pwd.lower():
        return "Le mot de passe ne doit pas contenir l'identifiant."
    if pwd != confirmation:
        return 'La confirmation du mot de passe ne correspond pas.'
    return None


def _deconnecter(motif=None):
    g.user = None
    session.clear()
    if request.path.startswith('/api/'):
        return jsonify({'error': 'non authentifié'}), 401
    if motif:
        flash(motif, 'error')
    return go('/login')


def _zone_plateforme():
    return request.path == '/plateforme' or request.path.startswith('/plateforme/')


def _securite_plateforme():
    """Console de la plateforme : comptes de l'hébergeur uniquement, jamais ceux d'une société."""
    if not session.get('pf'):
        return go('/plateforme/login')
    g.pf_user = one("""SELECT id, username, nom, actif, session_ver, doit_changer
                       FROM public.plateforme_users WHERE id=%s""", (session['pf'],))
    if (not g.pf_user or not g.pf_user['actif']
            or session.get('v') != g.pf_user['session_ver']
            or time.time() - session.get('t0', 0) > SESSION_MAX):
        g.pf_user = None
        session.clear()
        return go('/plateforme/login')
    if g.pf_user['doit_changer'] and request.endpoint not in PF_LIBRES:
        flash('Pour votre sécurité, choisissez un nouveau mot de passe avant de continuer.', 'warning')
        return go('/plateforme/compte')
    return None


@app.before_request
def securite():
    # En-tête Host inconnu (TRUSTED_HOSTS) : refus net, sans redirection
    if getattr(request.routing_exception, 'code', None) == 400:
        abort(400)
    # CSRF : toute requête modifiante doit venir de notre propre origine
    if request.method not in ('GET', 'HEAD', 'OPTIONS'):
        src = request.headers.get('Origin') or request.headers.get('Referer') or ''
        m = re.match(r'^https?://([^/]+)', src)
        if not m or m.group(1).lower() != request.host.lower():
            abort(403, description="Origine de la requête refusée.")
    if request.endpoint in PUBLIC_ENDPOINTS:
        return None
    if _zone_plateforme():
        return _securite_plateforme()
    if not session.get('uid') or not session.get('esp'):
        if request.path.startswith('/api/'):
            return jsonify({'error': 'non authentifié'}), 401
        if session.get('pf'):                 # un compte de la plateforme n'a pas d'espace société
            return go('/plateforme')
        nxt = request.full_path.rstrip('?') if request.method == 'GET' else ''
        return go('/login' + (f"?next={quote(nxt, safe='')}" if nxt and nxt != '/' else ''))
    # La requête est rattachée à l'espace de la société : elle ne verra que ses tables.
    # La fiche est relue à chaque requête : une société suspendue est déconnectée aussitôt.
    esp = ouvrir_espace(session['esp'])
    if not esp:
        return _deconnecter()
    if not esp['actif']:
        return _deconnecter('Cet espace est suspendu. Contactez votre prestataire.')
    # Le compte est relu à chaque requête : désactivation et changement de rôle immédiats
    g.user = one("SELECT id, username, nom, role, actif, session_ver, doit_changer "
                 "FROM users WHERE id=%s", (session['uid'],))
    if (not g.user or not g.user['actif']
            or session.get('v') != g.user['session_ver']            # mot de passe changé ailleurs
            or time.time() - session.get('t0', 0) > SESSION_MAX):   # session trop ancienne
        return _deconnecter()
    role = g.user['role']
    if g.user['doit_changer'] and request.endpoint not in LIBRE_ENDPOINTS:
        if request.path.startswith('/api/'):
            return jsonify({'error': 'changement de mot de passe requis'}), 403
        flash('Pour votre sécurité, choisissez un nouveau mot de passe avant de continuer.', 'warning')
        return go('/compte')
    if request.endpoint in ADMIN_ENDPOINTS and role != 'admin':
        journal('Accès refusé', f'{request.method} {request.path} (réservé aux administrateurs)')
        flash("Cette page est réservée aux administrateurs.", 'error')
        return go('/')
    if (role == 'lecture' and request.method not in ('GET', 'HEAD', 'OPTIONS')
            and request.endpoint not in LIBRE_ENDPOINTS):
        journal('Accès refusé', f'{request.method} {request.path} (compte en lecture seule)')
        flash("Votre compte est en lecture seule : modification refusée.", 'error')
        return go('/')
    return None


@app.after_request
def auditer(resp):
    """Journalise chaque modification à partir du message affiché à l'utilisateur :
    dans le journal de la société, ou dans celui de la plateforme pour la console."""
    if (request.method == 'POST' and resp.status_code < 400
            and request.endpoint not in ('login', 'logout', 'pf_login', 'pf_logout')):
        for cat, msg in session.get('_flashes', []):
            action = 'Modification' if cat in ('success', 'warning') else 'Refus'
            if g.get('user'):
                journal(action, f'{msg} — {request.path}')
            elif g.get('pf_user'):
                journal_pf(action, f'{msg} — {request.path}', espace=g.get('pf_espace', ''))
    return resp


@app.after_request
def entetes(resp):
    h = resp.headers
    h.setdefault('X-Frame-Options', 'DENY')
    h.setdefault('X-Content-Type-Options', 'nosniff')
    h.setdefault('Referrer-Policy', 'same-origin')
    h.setdefault('Content-Security-Policy', CSP)
    h.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=(), payment=(), usb=()')
    h.setdefault('Cross-Origin-Opener-Policy', 'same-origin')
    h.setdefault('Cross-Origin-Resource-Policy', 'same-origin')
    if request.endpoint not in ('static', 'serve_logo'):
        h['Cache-Control'] = 'no-store'           # rien de confidentiel dans le cache du navigateur
    return resp


@app.route('/healthz')
def healthz():
    one("SELECT 1 AS ok")
    return f'ok {VERSION}'


def connexion_bloquee(marque, username, ip):
    """Trop d'échecs récents ? Le décompte est commun à toutes les sociétés : répartir ses essais
    sur plusieurs codes société ne contourne pas le blocage par adresse.

    `marque` : le code de la société, '?' si le code saisi est mal formé, '*' pour la console."""
    r = one("""SELECT COUNT(*) FILTER (WHERE espace = %s AND lower(username) = lower(%s) AND ip = %s) AS a,
                      COUNT(*) FILTER (WHERE ip = %s) AS b,
                      COUNT(*) FILTER (WHERE espace = %s AND lower(username) = lower(%s)) AS c
               FROM public.tentatives
               WHERE ts > now() - make_interval(mins => %s)""",
            (marque, username, ip, ip, marque, username, FENETRE_MIN))
    return r['a'] >= MAX_ECHECS_COMPTE_IP or r['b'] >= MAX_ECHECS_IP or r['c'] >= MAX_ECHECS_COMPTE


def noter_echec(marque, username, ip):
    q("INSERT INTO public.tentatives (espace, username, ip) VALUES (%s,%s,%s)",
      (marque[:20], username[:60], ip[:60]))


def suite_sure(valeur):
    """Page à afficher après la connexion : uniquement un chemin de ce site."""
    valeur = valeur or ''
    return valeur if valeur.startswith('/') and not valeur.startswith('//') and '\\' not in valeur else '/'


# ─── FORMULAIRE REFUSÉ : jamais de page en réponse directe à son envoi ─────────
# Une page affichée en réponse à l'envoi d'un formulaire reste dans l'historique du navigateur comme « résultat d'un
# envoi ». Y revenir plus tard par la flèche « Précédent » (après une connexion réussie, par exemple) fait apparaître
# la page du navigateur « Renvoyer le formulaire ? » au lieu du logiciel. Un formulaire refusé répond donc par un
# renvoi (303) vers sa page, qui affiche le message ; l'historique ne contient ainsi que des pages ordinaires.
# Caractères d'un formulaire refusé gardés au plus : la session voyage dans un cookie, limité à 4 000 octets environ,
# qui porte aussi les messages en attente et les dernières suppressions (un texte qui ne se resserre pas y grossit d'un tiers)
SAISIE_GARDEE = 1500


def refus_connexion(message, adresse, **parametres):
    """Connexion refusée : le message sera affiché par la page de connexion, que le navigateur redemande."""
    flash(message, 'error')
    requete = urlencode({nom: valeur for nom, valeur in parametres.items() if valeur})
    return redirect(BASE_PATH + adresse + ('?' + requete if requete else ''), code=303)


def refus_saisie(message):
    """Formulaire de saisie refusé : le message et les valeurs saisies sont gardés, puis le navigateur redemande le
    formulaire ; saisie_gardee() les lui rend, une seule fois. Un champ trop long pour la session est laissé."""
    flash(message, 'error')
    champs, reste = {}, SAISIE_GARDEE
    for nom in request.form:
        valeur = request.form.get(nom, '')
        if len(nom) + len(valeur) <= reste:
            champs[nom] = valeur
            reste -= len(nom) + len(valeur)
    session['saisie'] = [request.path, champs]
    return redirect(BASE_PATH + request.path, code=303)


def saisie_gardee():
    """Valeurs du formulaire refusé juste avant, si c'est bien celui de cette page ; None sinon."""
    chemin, champs = session.pop('saisie', None) or (None, None)
    return champs if chemin == request.path else None


def session_societe_valide():
    """La session en cours est-elle celle d'un utilisateur de société encore valable ?"""
    if not session.get('uid') or not session.get('esp'):
        return False
    esp = ouvrir_espace(session['esp'])
    if not esp or not esp['actif']:
        return False
    u = one("SELECT actif, session_ver FROM users WHERE id=%s", (session['uid'],))
    return bool(u and u['actif'] and session.get('v') == u['session_ver']
                and time.time() - session.get('t0', 0) <= SESSION_MAX)


def session_plateforme_valide():
    """La session en cours est-elle celle d'un administrateur général encore valable ?"""
    if not session.get('pf'):
        return False
    u = one("SELECT actif, session_ver FROM public.plateforme_users WHERE id=%s", (session['pf'],))
    return bool(u and u['actif'] and session.get('v') == u['session_ver']
                and time.time() - session.get('t0', 0) <= SESSION_MAX)


def accueil_session():
    """Accueil de la personne déjà connectée : '/' pour un utilisateur de société, '/plateforme' pour
    un administrateur général, None si personne n'est connecté (ou si la session n'est plus valable).

    Sert aux deux pages de connexion : quelqu'un de connecté qui y revient (flèche « retour » du
    navigateur, favori) est renvoyé chez lui au lieu de revoir un formulaire de connexion."""
    if session_societe_valide():
        return '/'
    if session_plateforme_valide():
        return '/plateforme'
    return None


@app.route('/login', methods=['GET', 'POST'])
def login():
    nxt = suite_sure(request.values.get('next', ''))
    if request.method == 'GET':
        accueil = accueil_session()
        if accueil:
            return go(nxt if accueil == '/' else accueil)
    # Code proposé : celui du lien (…/login?societe=code) ou le dernier utilisé sur ce poste
    code = (request.args.get('societe') or request.cookies.get(COOKIE_SOCIETE) or '').strip().lower()[:20]
    if request.method == 'GET' and not code:
        # Une seule société sur l'installation : son code est proposé d'office
        actives = rows("SELECT code FROM public.espaces WHERE actif ORDER BY id LIMIT 2")
        if len(actives) == 1:
            code = actives[0]['code']
    if request.method == 'POST':
        ip = request.remote_addr or '?'
        code = request.form.get('societe', '').strip().lower()[:20]
        username = request.form.get('username', '').strip()[:60]
        pwd = request.form.get('password', '')[:200]
        esp = ouvrir_espace(code)                 # None : code inconnu ou mal formé
        marque = code if RE_CODE.fullmatch(code) else '?'
        # Refus : retour à la page de connexion (jamais une page en réponse à l'envoi, voir refus_connexion), avec
        # le code société saisi et la page demandée au départ
        retour = {'societe': code, 'next': nxt if nxt != '/' else ''}
        if connexion_bloquee(marque, username, ip):
            if esp:
                journal('Connexion bloquée', 'trop de tentatives', username=username)
            else:
                journal_pf('Connexion bloquée', 'trop de tentatives', username=username, espace=code)
            return refus_connexion(f'Trop de tentatives. Réessayez dans {FENETRE_MIN} minutes.', '/login', **retour)
        user = (one("SELECT * FROM users WHERE lower(username)=lower(%s) AND actif", (username,))
                if esp else None)
        # Même vérification, donc même temps de réponse, que le code ou le compte existe ou non
        ok = check_password_hash(user['password_hash'] if user else _HASH_LEURRE, pwd)
        if user and ok and not esp['actif']:
            journal('Connexion refusée', 'espace suspendu', username=user['username'], user_id=user['id'])
            return refus_connexion('Cet espace est suspendu. Contactez votre prestataire.', '/login', **retour)
        if user and ok:
            session.clear()                       # nouvelle session : pas de fixation de session
            session.permanent = True
            session['uid'], session['esp'] = user['id'], esp['code']
            session['v'], session['t0'] = user['session_ver'], int(time.time())
            journal('Connexion', username=user['username'], user_id=user['id'])
            resp = go(nxt)
            resp.set_cookie(COOKIE_SOCIETE, esp['code'], max_age=365 * 86400, httponly=True,
                            samesite='Lax', secure=PRODUCTION)
            return resp
        noter_echec(marque, username, ip)
        if esp:
            journal('Connexion échouée', username=username)
        else:
            journal_pf('Connexion échouée', 'code société inconnu', username=username, espace=code)
        # Un seul message : il ne dit pas si c'est le code, l'identifiant ou le mot de passe
        return refus_connexion('Code société, identifiant ou mot de passe incorrect.', '/login', **retour)
    return render_template('login.html', next=nxt, code=code)


@app.route('/logout', methods=['POST'])
def logout():
    if g.get('user'):
        journal('Déconnexion')
    session.clear()
    return go('/login')


@app.route('/compte/mot-de-passe', methods=['POST'])
def changer_mot_de_passe():
    f = request.form
    user = one("SELECT * FROM users WHERE id=%s", (g.user['id'],))
    nouveau = f.get('nouveau', '')
    if not check_password_hash(user['password_hash'], f.get('actuel', '')[:200]):
        flash('Mot de passe actuel incorrect.', 'error')
    elif nouveau == f.get('actuel', ''):
        flash("Le nouveau mot de passe doit être différent de l'ancien.", 'error')
    elif (err := mdp_erreur(nouveau, f.get('confirmation', ''), user['username'])):
        flash(err, 'error')
    else:
        # session_ver + 1 : toutes les autres sessions de ce compte sont déconnectées
        ver = one("""UPDATE users SET password_hash=%s, doit_changer=FALSE, session_ver=session_ver+1
                     WHERE id=%s RETURNING session_ver""",
                  (generate_password_hash(nouveau), user['id']))['session_ver']
        session['v'] = ver
        flash('Mot de passe modifié.', 'success')
        return go('/')
    return go('/compte')


@app.route('/compte')
def compte():
    return render_template('compte.html')


# ─── UTILISATEURS ET JOURNAL (administrateurs) ────────────────────────────────
@app.route('/utilisateurs')
def utilisateurs():
    data = rows("""SELECT id, username, nom, role, actif, doit_changer, created_at
                   FROM users ORDER BY username""")
    return render_template('utilisateurs.html', utilisateurs=data)


@app.route('/utilisateurs/new', methods=['POST'])
def utilisateur_new():
    f = request.form
    username = f.get('username', '').strip()
    role = f.get('role', '')
    err = None
    if not RE_IDENTIFIANT.fullmatch(username):
        err = MSG_IDENTIFIANT
    elif role not in ROLES:
        err = 'Rôle inconnu.'
    elif one("SELECT 1 AS x FROM users WHERE lower(username)=lower(%s)", (username,)):
        err = f"L'identifiant « {username} » existe déjà."
    else:
        err = mdp_erreur(f.get('password', ''), f.get('confirmation', ''), username)
    if err:
        flash(err, 'error')
    else:
        # doit_changer : l'administrateur ne connaît pas le mot de passe définitif
        q("""INSERT INTO users (username, nom, role, password_hash, doit_changer)
             VALUES (%s,%s,%s,%s,TRUE)""",
          (username, f.get('nom', '').strip()[:80], role, generate_password_hash(f.get('password', ''))))
        flash(f'Utilisateur « {username} » créé ({role}).', 'success')
    return go('/utilisateurs')


@app.route('/utilisateurs/<int:uid>/edit', methods=['POST'])
def utilisateur_edit(uid):
    f = request.form
    role, actif = f.get('role', ''), f.get('actif') == '1'
    cible = one("SELECT username FROM users WHERE id=%s", (uid,))
    if not cible:
        abort(404)
    if role not in ROLES:
        flash('Rôle inconnu.', 'error')
    elif uid == g.user['id'] and (role != 'admin' or not actif):
        # Garantit qu'il reste toujours au moins un administrateur actif
        flash('Vous ne pouvez pas retirer vos propres droits ni désactiver votre compte.', 'error')
    else:
        q("UPDATE users SET nom=%s, role=%s, actif=%s WHERE id=%s",
          (f.get('nom', '').strip()[:80], role, actif, uid))
        flash(f"Utilisateur « {cible['username']} » mis à jour ({role}, "
              f"{'actif' if actif else 'désactivé'}).", 'success')
    return go('/utilisateurs')


@app.route('/utilisateurs/<int:uid>/mot-de-passe', methods=['POST'])
def utilisateur_password(uid):
    f = request.form
    cible = one("SELECT username FROM users WHERE id=%s", (uid,))
    if not cible:
        abort(404)
    err = mdp_erreur(f.get('password', ''), f.get('confirmation', ''), cible['username'])
    if err:
        flash(err, 'error')
    else:
        lui_meme = uid == g.user['id']
        ver = one("""UPDATE users SET password_hash=%s, session_ver=session_ver+1, doit_changer=%s
                     WHERE id=%s RETURNING session_ver""",
                  (generate_password_hash(f.get('password', '')), not lui_meme, uid))['session_ver']
        if lui_meme:
            session['v'] = ver
        flash(f"Mot de passe de « {cible['username']} » réinitialisé.", 'success')
    return go('/utilisateurs')


@app.route('/utilisateurs/<int:uid>/delete', methods=['POST'])
def utilisateur_delete(uid):
    cible = one("SELECT username FROM users WHERE id=%s", (uid,))
    if not cible:
        abort(404)
    if uid == g.user['id']:
        flash('Vous ne pouvez pas supprimer votre propre compte.', 'error')
    else:
        q("DELETE FROM users WHERE id=%s", (uid,))
        flash(f"Utilisateur « {cible['username']} » supprimé.", 'warning')
    return go('/utilisateurs')


@app.route('/journal')
def journal_audit():
    filtre = request.args.get('q', '').strip()[:60]
    sql, params = "SELECT * FROM journal", []
    if filtre:
        sql += " WHERE username ILIKE %s OR action ILIKE %s OR detail ILIKE %s OR ip ILIKE %s"
        params = ['%' + filtre.replace('%', '').replace('_', '') + '%'] * 4
    data = rows(sql + " ORDER BY id DESC LIMIT 500", params)
    return render_template('journal.html', lignes=data, filtre=filtre)


# ─── MODULES DE PAGES ─────────────────────────────────────────────────────────
# Chaque module rattache ses pages à « app ». Ils sont importés ici, une fois le socle défini.
import vues_documents     # noqa: E402,F401  documents, bons, impression, pièces jointes
import vues_reglements    # noqa: E402,F401  règlements, échéancier, relevés, retenues à la source
import vues_base          # noqa: E402,F401  tableau de bord, paramètres, tiers, articles, exercices
import vues_etats         # noqa: E402,F401  TVA et exports comptables
import vues_courriel      # noqa: E402,F401  envoi par e-mail et relances
import vues_plateforme    # noqa: E402,F401  console de la plateforme : sociétés et opérateurs
import vues_scans         # noqa: E402,F401  factures d'achat scannées : envoi, lecture, saisie vérifiée
from vues_documents import DOC_SELECT, load_doc, load_totaux, synthese  # noqa: E402,F401

# ─── DÉMARRAGE ────────────────────────────────────────────────────────────────
if os.environ.get('SKIP_INIT_DB') != '1':
    init_db()
