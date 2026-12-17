import logging

import stripe
from django.core.management.base import BaseCommand

from integrations import stripe_sync

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Rattrapage périodique des imports Stripe (payouts / factures)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--limit",
            type=int,
            default=50,
            help="Nombre max d'éléments à parcourir par type (défaut 50).",
        )

    def handle(self, *args, **options):
        integration = stripe_sync.get_stripe_integration()
        if not integration.is_ready:
            self.stdout.write("Stripe non prêt — synchronisation ignorée.")
            return

        limit = options["limit"]
        try:
            created = stripe_sync.sync_stripe(integration, limit=limit)
        except stripe_sync.StripeError as error:
            logger.error("Stripe sync failed: %s", error)
            self.stderr.write(self.style.ERROR(str(error)))
            raise SystemExit(1) from error
        except stripe.StripeError as error:
            msg = error.user_message or str(error)
            logger.error("Stripe API error: %s", msg)
            self.stderr.write(self.style.ERROR(msg))
            raise SystemExit(1) from error

        count = len(created)
        msg = f"Stripe sync OK — {count} nouvelle(s) écriture(s)."
        logger.info(msg)
        self.stdout.write(self.style.SUCCESS(msg))
