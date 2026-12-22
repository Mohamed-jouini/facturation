#!/usr/bin/env bash
# Met à jour Facturna : récupère la dernière version sur GitHub, reconstruit et relance les conteneurs,
# puis affiche la version en service. Les données (base, logos, .env, sauvegardes) ne sont pas touchées.
# Usage :  sudo bash mettre-a-jour.sh
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"

if [ "$(id -u)" -ne 0 ]; then
  echo "Lancez ce script avec sudo :  sudo bash mettre-a-jour.sh" >&2
  exit 1
fi

AVANT="$(git rev-parse --short HEAD)"
echo "==> Récupération de la dernière version…"
git pull --ff-only
VERSION="$(git rev-parse --short HEAD)"
export VERSION
if [ "$AVANT" = "$VERSION" ]; then
  echo "    Aucune nouveauté sur GitHub (version $VERSION) : reconstruction quand même."
else
  echo "    Version $AVANT -> $VERSION"
fi

echo "==> Reconstruction et redémarrage…"
docker compose up -d --build

echo "==> Attente du démarrage de l'application…"
for _ in $(seq 1 30); do
  if REPONSE="$(docker compose exec -T app python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:5007/healthz').read().decode())" 2>/dev/null)"; then
    if [ "$REPONSE" = "ok $VERSION" ]; then
      echo "✅ Facturna est à jour : version $VERSION en service."
      exit 0
    fi
  fi
  sleep 2
done
echo "⚠️  L'application ne répond pas avec la version $VERSION. Consultez :  sudo docker compose logs --tail 40 app" >&2
exit 1
