#!/usr/bin/env bash
# Restauration d'une sauvegarde chiffrée de Facturna.
#   sudo bash restore.sh backups/facturna-AAAAMMJJ-HHMMSS.sql.gz.gpg     (base de données)
#   sudo bash restore.sh backups/logos-AAAAMMJJ-HHMMSS.tar.gz.gpg        (logos)
#   sudo bash restore.sh --verifier <fichier>                            (teste sans rien modifier)
# La clé est lue dans .env (BACKUP_KEY) ou, à défaut, demandée au clavier.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
umask 077

# Dossier GPG temporaire : aucun réglage ni trace dans le compte root, agent arrêté à la fin
export GNUPGHOME="$(mktemp -d)"
nettoyer_gpg() { gpgconf --kill gpg-agent >/dev/null 2>&1 || true; rm -rf "$GNUPGHOME"; }
trap nettoyer_gpg EXIT

VERIFIER=0
if [ "${1:-}" = "--verifier" ]; then VERIFIER=1; shift; fi
FICHIER="${1:-}"
if [ -z "$FICHIER" ] || [ ! -f "$FICHIER" ]; then
  echo "Usage : sudo bash restore.sh [--verifier] backups/<fichier>.gpg" >&2
  ls -1t backups/*.gpg 2>/dev/null | head -10 >&2 || true
  exit 1
fi

BACKUP_KEY=""
if [ -f .env ]; then
  BACKUP_KEY="$(grep -E '^BACKUP_KEY=' .env | tail -1 | cut -d= -f2- | tr -d '[:space:]' || true)"
fi
if [ -z "$BACKUP_KEY" ]; then
  read -r -s -p "Clé de sauvegarde (BACKUP_KEY) : " BACKUP_KEY; echo
  BACKUP_KEY="$(printf '%s' "$BACKUP_KEY" | tr -d '[:space:]')"
fi
dechiffrer() { gpg --batch --quiet --pinentry-mode loopback --passphrase-fd 3 --decrypt "$1" 3<<<"$BACKUP_KEY"; }

# La restauration REMPLACE toute la base : avant de recharger la sauvegarde, on retire les espaces de
# toutes les sociétés et le registre. Ainsi, il ne reste rien d'une société créée après la sauvegarde,
# ni d'une table ajoutée depuis par une version plus récente du logiciel.
nettoyage_sql() { cat <<'SQL'
-- NETTOYAGE-DEBUT
DO $nettoyage$
DECLARE s text;
BEGIN
  FOR s IN SELECT nspname FROM pg_namespace WHERE nspname LIKE 'soc\_%' LOOP
    EXECUTE format('DROP SCHEMA %I CASCADE', s);
  END LOOP;
END
$nettoyage$;
DROP VIEW IF EXISTS public.v_avoirs_lies, public.v_regle, public.v_totaux, public.v_lignes CASCADE;
DROP TABLE IF EXISTS public.espaces, public.plateforme_users, public.plateforme_journal, public.tentatives,
                     public.societe, public.users, public.journal, public.tiers, public.exercices,
                     public.documents, public.lignes, public.meta, public.reglements, public.articles,
                     public.pieces, public.envois, public.scans CASCADE;
-- NETTOYAGE-FIN
SQL
}

# Toujours vérifier avant de toucher à quoi que ce soit
if ! dechiffrer "$FICHIER" 2>/dev/null | gzip -t 2>/dev/null; then
  echo "❌ Impossible de déchiffrer ce fichier : clé incorrecte ou fichier endommagé." >&2
  exit 1
fi
echo "✅ Fichier déchiffré et intègre : $FICHIER"
[ "$VERIFIER" = "1" ] && exit 0

case "$FICHIER" in
  *.sql.gz.gpg)
    echo "ATTENTION : la base actuelle sera REMPLACÉE par le contenu de cette sauvegarde,"
    echo "            pour TOUTES les sociétés (celles créées depuis la sauvegarde disparaîtront)."
    read -r -p "Tapez RESTAURER pour confirmer : " REP
    [ "$REP" = "RESTAURER" ] || { echo "Annulé."; exit 0; }
    echo "==> Sauvegarde de sécurité de l'état actuel…"
    bash ./backup.sh
    echo "==> Arrêt de l'application, restauration…"
    docker compose stop app relances
    # Une seule transaction (-1) : en cas d'erreur, la base reste exactement comme avant
    { nettoyage_sql; dechiffrer "$FICHIER" | gunzip; } \
      | docker compose exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -1 -q -f - -U "$POSTGRES_USER" -d "$POSTGRES_DB"' >/dev/null
    docker compose start app relances
    echo "✅ Base restaurée."
    ;;
  *.tar.gz.gpg)
    read -r -p "Remplacer les logos actuels ? [o/N] " REP
    case "$REP" in o|O|oui|y|Y) ;; *) echo "Annulé."; exit 0 ;; esac
    dechiffrer "$FICHIER" | docker compose exec -T app tar -C /data -xzf -
    echo "✅ Logos restaurés."
    ;;
  *)
    echo "Type de fichier inconnu (attendu : *.sql.gz.gpg ou *.tar.gz.gpg)." >&2; exit 1 ;;
esac
