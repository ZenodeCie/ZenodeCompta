#!/usr/bin/env bash
# Déploie la branche `dev` sur l'instance bêta locale (PM2, port 8000).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

export PATH="/home/titouan/.local/node/bin:$PATH"

branch="$(git rev-parse --abbrev-ref HEAD)"
if [[ "$branch" != "dev" ]]; then
  echo "Erreur: déployer uniquement depuis la branche dev (actuelle: $branch)" >&2
  exit 1
fi

if [[ ! -d .venv ]]; then
  echo "Erreur: .venv manquant" >&2
  exit 1
fi

# shellcheck disable=SC1091
source .venv/bin/activate

pip install -r requirements.txt -q
python manage.py migrate --noinput
python manage.py collectstatic --noinput

if pm2 describe zenode-compta-beta >/dev/null 2>&1; then
  pm2 restart ecosystem.config.cjs --only zenode-compta-beta --update-env
else
  # Migration depuis l'ancien nom PM2
  if pm2 describe zenode-compta >/dev/null 2>&1; then
    pm2 delete zenode-compta
  fi
  pm2 start ecosystem.config.cjs --only zenode-compta-beta
fi

# Rattrapage Stripe horaire (cron PM2).
if pm2 describe zenode-stripe-sync >/dev/null 2>&1; then
  pm2 restart ecosystem.config.cjs --only zenode-stripe-sync --update-env
else
  pm2 start ecosystem.config.cjs --only zenode-stripe-sync
fi

pm2 save
echo "Bêta à jour sur http://127.0.0.1:8000 (branche dev)"
echo "Cron Stripe : zenode-stripe-sync (toutes les heures)"
