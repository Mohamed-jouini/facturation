#!/usr/bin/env bash
# Installation de Facturna sur Ubuntu 24.04 (Docker + PostgreSQL + HTTPS)
# Usage :  sudo bash install.sh [domaine]
set -euo pipefail

DOMAIN_DEFAUT="facturna.d-technology.tn"
cd "$(dirname "$(readlink -f "$0")")"

if [ "$(id -u)" -ne 0 ]; then
  echo "Lancez ce script avec sudo :  sudo bash install.sh" >&2
  exit 1
fi

# ── 1. Docker (dépôt officiel) ────────────────────────────────────────────────
if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
  echo "==> Installation de Docker…"
  apt-get update
  apt-get install -y ca-certificates curl openssl
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  . /etc/os-release
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${UBUNTU_CODENAME:-$VERSION_CODENAME} stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  systemctl enable --now docker
else
  echo "==> Docker est déjà installé."
fi

# ── 2. Fichier .env (secrets générés une seule fois) ──────────────────────────
NOUVEAU_ENV=0
if [ ! -f .env ]; then
  DOMAIN="${1:-$DOMAIN_DEFAUT}"
  umask 077
  cat > .env <<EOF
DOMAIN=${DOMAIN}
POSTGRES_DB=facturna
POSTGRES_USER=facturna
POSTGRES_PASSWORD=$(openssl rand -hex 24)
SECRET_KEY=$(openssl rand -hex 32)
ADMIN_USER=admin
ADMIN_PASSWORD=$(openssl rand -base64 12 | tr -d '/+=')
TZ=Africa/Tunis
# Clé de chiffrement des sauvegardes : à conserver aussi HORS du serveur
BACKUP_KEY=$(openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | cut -c1-44)
EOF
  NOUVEAU_ENV=1
  echo "==> Fichier .env créé (domaine : ${DOMAIN})."
else
  echo "==> Fichier .env existant conservé."
fi
chmod 600 .env
DOMAIN="$(grep -E '^DOMAIN=' .env | cut -d= -f2-)"

# ── 3. Pare-feu ───────────────────────────────────────────────────────────────
if command -v ufw >/dev/null 2>&1 && ufw status | grep -q "Status: active"; then
  ufw allow 80/tcp
  ufw allow 443/tcp
  ufw allow 443/udp
fi

# ── 4. Vérification DNS (information seulement) ───────────────────────────────
IP_DNS="$(getent ahostsv4 "$DOMAIN" 2>/dev/null | awk 'NR==1{print $1}' || true)"
if [ -z "$IP_DNS" ]; then
  echo "!!  Attention : $DOMAIN ne résout vers aucune adresse."
  echo "    Créez un enregistrement DNS de type A vers l'IP publique de ce serveur,"
  echo "    sinon le certificat HTTPS ne pourra pas être obtenu."
else
  echo "==> DNS : $DOMAIN -> $IP_DNS (doit être l'IP publique de ce serveur)."
fi

# ── 5. Construction et démarrage ──────────────────────────────────────────────
echo "==> Construction et démarrage des conteneurs…"
VERSION="$(git rev-parse --short HEAD 2>/dev/null || echo dev)" docker compose up -d --build

echo "==> Attente du démarrage de l'application…"
for _ in $(seq 1 30); do
  if docker compose exec -T app python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5007/healthz')" >/dev/null 2>&1; then
    OK=1; break
  fi
  sleep 2
done

echo
docker compose ps
echo
if [ "${OK:-0}" = "1" ]; then
  echo "✅ Facturna est démarré."
  echo "   Console de la plateforme (créer et suivre les sociétés) :  https://${DOMAIN}/plateforme"
  echo "   Connexion des utilisateurs d'une société                 :  https://${DOMAIN}"
  # Les PDF joints aux e-mails sont fabriqués par Chromium : on vérifie qu'il fonctionne
  if docker compose exec -T app python -c "import pdf; assert pdf.html_vers_pdf('<p>essai</p>')[:5] == b'%PDF-'" >/dev/null 2>&1; then
    echo "✅ Génération des PDF : fonctionne."
  else
    echo "⚠️  Génération des PDF : échec. L'impression depuis l'écran reste possible, mais pas l'envoi"
    echo "    des documents par e-mail. Détail :"
    echo "    docker compose exec app python -c \"import pdf; pdf.html_vers_pdf('<p>essai</p>')\""
  fi
else
  echo "⚠️  L'application ne répond pas encore. Consultez :  docker compose logs app"
fi
if [ "$NOUVEAU_ENV" = "1" ]; then
  echo "   Identifiant et mot de passe initiaux de la CONSOLE : lignes ADMIN_USER / ADMIN_PASSWORD du fichier"
  echo "   $(pwd)/.env   (sudo grep ADMIN .env)"
  echo "   Ce mot de passe est provisoire : la console impose d'en choisir un nouveau à la première connexion."
  echo "   Dans la console, créez ensuite chaque société (son code, son administrateur) : ses utilisateurs"
  echo "   se connectent sur https://${DOMAIN} avec le code société, leur identifiant et leur mot de passe."
  echo "   Ensuite, pour durcir le serveur :  sudo bash securiser-serveur.sh"
  echo "   IMPORTANT : notez hors du serveur la ligne BACKUP_KEY de .env (sudo grep BACKUP_KEY .env)."
  echo "   Sans cette clé, les sauvegardes chiffrées sont illisibles."
fi
