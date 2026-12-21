#!/usr/bin/env bash
# Durcissement du serveur Ubuntu 24.04 qui héberge Facturna.
#   - pare-feu : seuls SSH, 80 et 443 restent ouverts
#   - fail2ban : bannit les adresses qui forcent SSH
#   - mises à jour de sécurité automatiques
#   - sauvegarde quotidienne de la base (02 h 00)
# Usage :  sudo bash securiser-serveur.sh
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
DOSSIER="$(pwd)"

if [ "$(id -u)" -ne 0 ]; then
  echo "Lancez ce script avec sudo :  sudo bash securiser-serveur.sh" >&2
  exit 1
fi

# Port(s) SSH réellement utilisés : on ne doit jamais se couper l'accès
PORTS_SSH="$(sshd -T 2>/dev/null | awk '$1=="port"{print $2}' | sort -u | tr '\n' ' ')"
[ -n "${PORTS_SSH// }" ] || PORTS_SSH="22"

echo "Ce script va :"
echo "  1. activer le pare-feu ufw (ouverts : SSH ${PORTS_SSH}, 80, 443 ; tout le reste fermé en entrée)"
echo "  2. installer fail2ban (protection de SSH)"
echo "  3. activer les mises à jour de sécurité automatiques"
echo "  4. planifier une sauvegarde quotidienne de Facturna à 02 h 00"
read -r -p "Continuer ? [o/N] " REP
case "$REP" in o|O|oui|Oui|y|Y) ;; *) echo "Annulé."; exit 0 ;; esac

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y ufw fail2ban unattended-upgrades

# ── 1. Pare-feu ──
ufw default deny incoming
ufw default allow outgoing
for P in $PORTS_SSH; do ufw limit "${P}/tcp" comment 'SSH'; done
ufw allow 80/tcp  comment 'HTTP (redirection vers HTTPS)'
ufw allow 443/tcp comment 'HTTPS'
ufw allow 443/udp comment 'HTTP/3'
ufw --force enable

# ── 2. fail2ban ──
cat > /etc/fail2ban/jail.d/facturna-ssh.local <<EOF
[sshd]
enabled  = true
port     = $(echo $PORTS_SSH | tr ' ' ',')
maxretry = 5
findtime = 10m
bantime  = 1h
EOF
systemctl enable --now fail2ban
systemctl restart fail2ban

# ── 3. Mises à jour de sécurité automatiques ──
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOF
systemctl enable --now unattended-upgrades

# ── 4. Sauvegarde quotidienne + droits des fichiers sensibles ──
cat > /etc/cron.d/facturna-backup <<EOF
0 2 * * * root ${DOSSIER}/backup.sh >> /var/log/facturna-backup.log 2>&1
EOF
chmod 644 /etc/cron.d/facturna-backup
chmod +x "${DOSSIER}/backup.sh"
[ -f "${DOSSIER}/.env" ] && chown root:root "${DOSSIER}/.env" && chmod 600 "${DOSSIER}/.env"
mkdir -p "${DOSSIER}/backups" && chmod 700 "${DOSSIER}/backups"

echo
ufw status verbose | sed -n '1,20p'
echo
echo "✅ Serveur durci."
echo "   Recommandé ensuite, à la main : connexion SSH par clé puis 'PasswordAuthentication no'"
echo "   dans /etc/ssh/sshd_config, et copie régulière du dossier backups/ hors du serveur."
echo "   Remarque : Docker publie les ports 80/443 lui-même ; la base PostgreSQL n'est publiée nulle part."
