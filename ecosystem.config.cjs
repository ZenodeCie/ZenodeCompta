// Bêta locale (machine zcompta-beta) — déployer depuis la branche `dev`.
// Relancer : ./scripts/deploy-beta.sh
module.exports = {
  apps: [
    {
      name: "zenode-compta-beta",
      cwd: __dirname,
      script: ".venv/bin/gunicorn",
      args: "zenode.wsgi --bind 0.0.0.0:8000 --workers 2 --access-logfile - --error-logfile -",
      interpreter: "none",
      // Domaines / secrets : éditer le fichier .env à la racine du projet
      env: {
        DJANGO_SETTINGS_MODULE: "zenode.settings",
        APP_ENV: "beta",
      },
    },
    {
      name: "zenode-stripe-sync",
      cwd: __dirname,
      script: ".venv/bin/python",
      args: "manage.py sync_stripe",
      interpreter: "none",
      cron_restart: "0 * * * *",
      autorestart: false,
      watch: false,
      env: {
        DJANGO_SETTINGS_MODULE: "zenode.settings",
        APP_ENV: "beta",
      },
    },
  ],
};
