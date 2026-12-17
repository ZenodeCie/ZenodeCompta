# Zenode Compta

Comptabilité de trésorerie pour les petites associations : comptes bancaires,
caisse espèces, recettes et dépenses, justificatifs, notes de frais.

Le but est de rester simple : une application Django, une base SQLite, pas de
JavaScript à compiler. Tout tient dans un dossier qu'on peut sauvegarder en le
copiant.

## Fonctionnalités

- Plusieurs comptes (banque, caisse), avec solde initial et relevé avec solde progressif
- Recettes et dépenses classées par catégorie, pointage des opérations
- Virements internes entre comptes (dépôt d'espèces en banque, etc.)
- Justificatifs (PDF ou images) attachés aux opérations, servis uniquement aux utilisateurs connectés
- Notes de frais : saisie par les membres, validation, remboursement ou abandon de frais
- Exercices comptables, avec clôture qui verrouille les écritures
- Compte de résultat et statistiques par exercice, rapport PDF (pièces justificatives incluses), export CSV, liste des opérations sans justificatif
- Intégrations externes : Stripe (webhook + synchronisation manuelle + rattrapage horaire)
- Sécurité : A2F (TOTP), politiques configurables, verrouillage login, journal d'audit, durcissement HTTPS en production

## Rôles

| Groupe       | Droits                                                          |
|--------------|-----------------------------------------------------------------|
| `treasurer`  | Tout : saisie, validation et paiement des notes de frais, clôture |
| `viewer`     | Lecture seule sur la comptabilité (vérificateur aux comptes)    |
| `member`     | Crée ses propres notes de frais et suit leur statut             |

Les groupes sont créés automatiquement. Les trésoriers gèrent les utilisateurs
et les paramètres dans **Administration** (`/administration/`), sans passer
par l’admin Django.

## Démarrer en local

Python 3.11 ou plus.

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements-dev.txt

export DEBUG=1
python manage.py migrate
python manage.py runserver
```

Au premier accès, un **assistant de configuration** demande le nom de l’association,
le compte administrateur, l’exercice et le compte de trésorerie. Aucune donnée
n’est préchargée.

Tests et lint :

```sh
pytest
ruff check . && ruff format --check .
```

## Héberger

### Avec Docker

```sh
cp .env.example .env    # puis renseigner SECRET_KEY et ALLOWED_HOSTS
docker compose up -d --build
docker compose exec web python manage.py createsuperuser
```

L'application écoute sur le port 8000. Placez-la derrière un reverse proxy
(Caddy, nginx, Traefik…) qui gère le HTTPS.

Les données sont dans `./data` sur l'hôte. Le conteneur tourne avec l'UID 1000 :
si besoin, `chown 1000 data`.

### Sans Docker

```sh
pip install -r requirements.txt
export SECRET_KEY=... ALLOWED_HOSTS=compta.example.org DATA_DIR=/var/lib/zenode
python manage.py migrate
python manage.py collectstatic --noinput
gunicorn zenode.wsgi --bind 127.0.0.1:8000
```

### Configuration

| Variable               | Défaut                 | Rôle                                                  |
|------------------------|------------------------|-------------------------------------------------------|
| `SECRET_KEY`           | —                      | Obligatoire en production                             |
| `ALLOWED_HOSTS`        | `localhost,127.0.0.1`  | Noms de domaine acceptés, séparés par des virgules   |
| `CSRF_TRUSTED_ORIGINS` | —                      | Ex. `https://compta.example.org` derrière un proxy    |
| `TRUST_PROXY`          | `0`                    | `1` si Cloudflare/nginx (`X-Forwarded-Proto`)         |
| `DATA_DIR`             | `./data`               | Base SQLite et justificatifs                          |
| `SECURE_COOKIES`       | `0`                    | `1` pour des cookies HTTPS uniquement                 |
| `DEBUG`                | `0`                    | `1` en développement seulement                        |

## Rapport d'exercice

Depuis **Rapports**, pour l'exercice choisi :

- **Statistiques** : évolution mensuelle, répartition par catégorie, trésorerie, comparaison avec l'exercice précédent, taux de justificatifs et de pointage
- **Rapport PDF** : le même dossier en A4 (compte de résultat, situation de trésorerie, relevés, journal, notes de frais, contrôles) avec les pièces justificatives en annexe
- **PDF sans pièces** : la même synthèse, sans les scans
- les exports CSV existants (compte de résultat et journal)

Le trésorier et le vérificateur peuvent les télécharger. La sauvegarde ZIP de l'administration reste une copie technique de l'instance, distincte de ce rapport.

## Sauvegarde

Tout est dans `DATA_DIR` : `zenode.sqlite3` et le dossier `media/` des
justificatifs. Pour une copie cohérente de la base pendant que l'application
tourne :

```sh
sqlite3 data/zenode.sqlite3 ".backup data/backup.sqlite3"
tar czf zenode-$(date +%F).tar.gz data/backup.sqlite3 data/media
```

Restaurer revient à remettre ces fichiers en place.

## Organisation du code

```
zenode/     configuration Django
treasury/   comptes, catégories, opérations, virements, justificatifs, exercices
claims/     notes de frais (claims/services.py contient le cycle de vie)
reports/       tableau de bord, compte de résultat, statistiques, rapport PDF, exports CSV
integrations/  Stripe et futures connexions API (clés chiffrées, webhooks)
security/      A2F, politiques, verrouillage, journal d'audit
templates/     gabarits communs
static/        CSS, polices, logo, Pico.css et htmx
tests/         tests pytest
```

### Stripe

Dans **Administration** → Intégrations → Stripe :

1. Coller la clé secrète API (`sk_…`) et le secret webhook (`whsec_…`)
2. Choisir le compte bancaire et la catégorie de recette
3. Activer l'intégration
4. Choisir **ce qu’il faut importer** : virements banque (payouts, net — recommandé),
   factures brutes, ou les deux
5. Dans Stripe, créer un webhook vers `/integrations/stripe/webhook/` pour les
   événements indiqués sur la page (ex. `payout.paid`)

Par défaut seuls les **payouts** (montant net en banque) sont importés. Une pièce
justificative est attachée automatiquement. Les clés sont chiffrées avec `SECRET_KEY`.

En déploiement PM2 (`ecosystem.config.cjs`), un cron `zenode-stripe-sync` exécute
`manage.py sync_stripe` **toutes les heures** pour rattraper les événements manqués
(en complément du webhook et du bouton manuel).

### Sécurité

Dans **Administration** → Sécurité :

- Politique A2F : optionnelle, obligatoire pour les trésoriers, ou pour tous
- Verrouillage après N échecs de connexion
- Expiration de session par inactivité
- Journal d'audit (connexions, A2F, users, backups, Stripe…)

Chaque utilisateur active l'A2F depuis le menu **Sécurité** (application TOTP +
codes de secours). Avec `DEBUG=0`, cookies sécurisés, HSTS et redirect HTTPS sont
activés (voir `.env.example` : `TRUST_PROXY`, `SECURE_COOKIES`, `SECURE_SSL_REDIRECT`).


## Licence

MIT, voir [LICENSE](LICENSE).
