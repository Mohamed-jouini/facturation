#!/usr/bin/env bash
# Sauvegarde CHIFFRÉE (AES-256) de la base PostgreSQL et des logos dans ./backups — 14 jours conservés.
# La clé est BACKUP_KEY dans .env : sans elle, une sauvegarde est illisible. Gardez-en une copie HORS du serveur.
# Restauration :  sudo bash restore.sh backups/facturna-XXXX.sql.gz.gpg
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
umask 077

# Dossier GPG temporaire : aucun réglage ni trace dans le compte root, agent arrêté à la fin
export GNUPGHOME="$(mktemp -d)"
nettoyer_gpg() { gpgconf --kill gpg-agent >/dev/null 2>&1 || true; rm -rf "$GNUPGHOME"; }
trap nettoyer_gpg EXIT

command -v gpg >/dev/null 2>&1 || { echo "gpg est introuvable : sudo apt-get install -y gnupg" >&2; exit 1; }
[ -f .env ] || { echo "Fichier .env introuvable dans $(pwd)" >&2; exit 1; }

# ── Clé de chiffrement (créée au premier lancement si .env n'en contient pas) ──
lire_cle() { grep -E '^BACKUP_KEY=' .env | tail -1 | cut -d= -f2- | tr -d '[:space:]' || true; }
BACKUP_KEY="$(lire_cle)"
if [ -z "$BACKUP_KEY" ]; then
  # Lettres et chiffres uniquement : aucune ambiguïté de copie ni de fin de ligne
  NOUVELLE="$(openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | cut -c1-44)"
  printf '\n# Clé de chiffrement des sauvegardes : à conserver aussi HORS du serveur\nBACKUP_KEY=%s\n' "$NOUVELLE" >> .env
  chmod 600 .env
  BACKUP_KEY="$(lire_cle)"            # relue depuis .env : c'est cette valeur qui servira à restaurer
  echo "!!  Nouvelle clé de sauvegarde créée dans .env (ligne BACKUP_KEY)."
  echo "    Copiez-la maintenant dans un endroit sûr hors de ce serveur : sans elle, aucune restauration possible."
fi
if [ "${#BACKUP_KEY}" -lt 20 ]; then
  echo "BACKUP_KEY est trop courte (20 caractères au moins)." >&2; exit 1
fi

chiffrer()   { gpg --batch --yes --quiet --pinentry-mode loopback --passphrase-fd 3 \
                   --symmetric --cipher-algo AES256 --compress-algo none -o "$1" 3<<<"$BACKUP_KEY"; }
dechiffrer() { gpg --batch --quiet --pinentry-mode loopback --passphrase-fd 3 --decrypt "$1" 3<<<"$BACKUP_KEY"; }

mkdir -p backups
chmod 700 backups
STAMP="$(date +%Y%m%d-%H%M%S)"
BASE="backups/facturna-${STAMP}.sql.gz.gpg"
LOGOS="backups/logos-${STAMP}.tar.gz.gpg"
trap 'rm -f "${BASE}.tmp" "${LOGOS}.tmp"; nettoyer_gpg' EXIT

# Les données ne touchent jamais le disque en clair : pg_dump → gzip → chiffrement
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists' \
  | gzip | chiffrer "${BASE}.tmp"
docker compose exec -T app tar -C /data -czf - logos | chiffrer "${LOGOS}.tmp"

# Contrôle : chaque fichier doit se déchiffrer et se décompresser, sinon il n'est pas conservé
dechiffrer "${BASE}.tmp"  | gzip -t
dechiffrer "${LOGOS}.tmp" | gzip -t
[ "$(dechiffrer "${BASE}.tmp" | gunzip | grep -c 'PostgreSQL database dump complete')" -ge 1 ] \
  || { echo "Sauvegarde incomplète : la fin du dump est absente." >&2; exit 1; }
mv "${BASE}.tmp" "$BASE"
mv "${LOGOS}.tmp" "$LOGOS"

find backups -type f \( -name '*.gpg' -o -name '*.sql.gz' -o -name '*.tar.gz' \) -mtime +14 -delete
echo "$(date '+%F %T') sauvegarde chiffrée OK : ${BASE} ($(du -h "$BASE" | cut -f1))"
