#!/usr/bin/env bash
# Banc d'essai de backup.sh / restore.sh avec un faux « docker » (simule pg_dump, psql, tar).
# Usage : bash essai_sauvegarde.sh <dossier de l'application> <dossier de travail>
A="$1"; T="$2"
rm -rf "$T"; mkdir -p "$T/bin" "$T/logos-src/logos"; cd "$T" || exit 1
cp "$A/backup.sh" "$A/restore.sh" .
cat > bin/docker <<'FAUX'
#!/usr/bin/env bash
D="$(cd "$(dirname "$0")/.." && pwd)"
case "$*" in
  *pg_dump*) [ -f "$D/panne" ] && exit 1
             printf -- '-- PostgreSQL database dump\nCREATE TABLE documents (id int);\n-- FACTURE-SECRETE FA-2026-0001 client Alpha 1 205.750\n-- PostgreSQL database dump complete\n' ;;
  *"tar -C /data -czf"*) tar -C "$D/logos-src" -czf - logos ;;
  *psql*) cat > "$D/recu-par-psql.sql" ;;
  *"tar -C /data -xzf"*) mkdir -p "$D/logos-restaures" && tar -C "$D/logos-restaures" -xzf - ;;
  *) echo "[faux docker] $*" >&2 ;;
esac
FAUX
chmod +x bin/docker; echo "PNGDATA" > logos-src/logos/logo.png; printf 'DOMAIN=test\nPOSTGRES_PASSWORD=x\n' > .env
export PATH="$T/bin:$PATH"
ECHECS=0
ok() { if [ "$2" = "$3" ]; then echo "OK   $1"; else echo "FAIL $1   [obtenu: $2 ; attendu: $3]"; ECHECS=$((ECHECS+1)); fi; }

bash backup.sh >sortie1.txt 2>&1; ok "1. sauvegarde réussie (clé créée)" "$?" 0
ok "   une seule ligne BACKUP_KEY dans .env" "$(grep -c '^BACKUP_KEY=' .env)" 1
ok "   clé de 44 caractères" "$(grep '^BACKUP_KEY=' .env | cut -d= -f2- | tr -d '[:space:]' | wc -c | tr -d ' ')" 44
F=$(ls backups/facturna-*.gpg 2>/dev/null | head -1); L=$(ls backups/logos-*.gpg 2>/dev/null | head -1)
ok "2. aucun texte en clair dans le fichier" "$(grep -c 'FACTURE-SECRETE' "$F")" 0
ok "   chiffrement AES-256" "$(file "$F" | grep -c 'AES with 256-bit key')" 1
bash restore.sh --verifier "$F" >/dev/null 2>&1; ok "3. vérification avec la bonne clé" "$?" 0
echo RESTAURER | bash restore.sh "$F" >/dev/null 2>&1; ok "4. restauration de la base" "$?" 0
ok "   contenu reçu par psql" "$(grep -c 'FACTURE-SECRETE' recu-par-psql.sql 2>/dev/null)" 1
ok "   espaces des sociétés retirés avant le rechargement" "$(head -5 recu-par-psql.sql 2>/dev/null | grep -c 'NETTOYAGE-DEBUT')" 1
ok "   nettoyage placé avant le contenu de la sauvegarde" "$(awk '/DROP SCHEMA %I CASCADE/{n=NR} /FACTURE-SECRETE/{f=NR} END{print (n && f && n < f) ? "avant" : "non"}' recu-par-psql.sql 2>/dev/null)" "avant"
ok "   sauvegarde de sécurité faite avant" "$(ls backups/facturna-*.gpg | wc -l | tr -d ' ')" 2
echo o | bash restore.sh "$L" >/dev/null 2>&1; ok "5. restauration des logos" "$(cat logos-restaures/logos/logo.png 2>/dev/null)" "PNGDATA"
cp .env .env.bon; sed -i 's/^BACKUP_KEY=.*/BACKUP_KEY=mauvaise-cle-de-vingt-caracteres/' .env
bash restore.sh --verifier "$F" >/dev/null 2>&1; ok "6. mauvaise clé refusée" "$?" 1
cp .env.bon .env
cp "$F" backups/corrompu.sql.gz.gpg; printf 'XXXX' | dd of=backups/corrompu.sql.gz.gpg bs=1 seek=60 conv=notrunc 2>/dev/null
bash restore.sh --verifier backups/corrompu.sql.gz.gpg >/dev/null 2>&1; ok "7. fichier corrompu refusé" "$?" 1
rm -f backups/corrompu.sql.gz.gpg recu-par-psql.sql
echo non | bash restore.sh "$F" >/dev/null 2>&1; ok "8. annulation : psql non appelé" "$([ -f recu-par-psql.sql ] && echo appelé || echo non)" "non"
touch panne; N=$(ls backups | wc -l | tr -d ' ')
bash backup.sh >/dev/null 2>&1; ok "9. pg_dump en panne : code d'erreur" "$?" 1
ok "   aucun fichier partiel conservé" "$(ls backups | wc -l | tr -d ' ')" "$N"
rm panne
K=$(grep '^BACKUP_KEY=' .env | cut -d= -f2- | tr -d '[:space:]'); mv .env .env.cache
echo "$K" | bash restore.sh --verifier "$F" >/dev/null 2>&1; ok "10. clé saisie au clavier, sans .env" "$?" 0
mv .env.cache .env
bash backup.sh >/dev/null 2>&1; ok "11. sauvegarde suivante : même clé" "$(grep -c '^BACKUP_KEY=' .env)" 1
bash restore.sh --verifier "$F" >/dev/null 2>&1; ok "    l'ancienne sauvegarde reste lisible" "$?" 0
echo; echo "ÉCHECS : $ECHECS"
cd /; rm -rf "$T"
exit "$ECHECS"
