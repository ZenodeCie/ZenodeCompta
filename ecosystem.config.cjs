module.exports = {
  apps: [
    {
      name: "zenode-compta",
      cwd: __dirname,
      script: ".venv/bin/gunicorn",
      args: "zenode.wsgi --bind 0.0.0.0:8000 --workers 2 --access-logfile - --error-logfile -",
      interpreter: "none",
      // Domaines / secrets : éditer le fichier .env à la racine du projet
      env: {
        // Minimal bootstrap ; le reste vient de .env (chargé par zenode.settings)
        DJANGO_SETTINGS_MODULE: "zenode.settings",
      },
    },
  ],
};
