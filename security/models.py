from django.conf import settings
from django.db import models
from django.utils import timezone


class Require2FA(models.TextChoices):
    OFF = "off", "Désactivée (optionnelle)"
    TREASURERS = "treasurers", "Obligatoire pour les trésoriers"
    ALL = "all", "Obligatoire pour tous"


class SecuritySettings(models.Model):
    """Singleton des politiques de sécurité de l'instance."""

    require_2fa = models.CharField(
        "politique A2F",
        max_length=20,
        choices=Require2FA,
        default=Require2FA.OFF,
    )
    max_failed_logins = models.PositiveSmallIntegerField(
        "échecs avant verrouillage",
        default=5,
        help_text="0 = pas de verrouillage automatique.",
    )
    lockout_minutes = models.PositiveSmallIntegerField(
        "durée de verrouillage (minutes)",
        default=15,
    )
    session_idle_minutes = models.PositiveSmallIntegerField(
        "expiration d'inactivité (minutes)",
        default=0,
        help_text="0 = durée de session Django par défaut.",
    )
    audit_retention_days = models.PositiveSmallIntegerField(
        "rétention du journal (jours)",
        default=365,
        help_text="0 = conserver indéfiniment.",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "paramètres de sécurité"
        verbose_name_plural = "paramètres de sécurité"

    def __str__(self):
        return "Paramètres de sécurité"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class AuditEvent(models.Model):
    class Action(models.TextChoices):
        LOGIN_SUCCESS = "login_success", "Connexion réussie"
        LOGIN_FAILURE = "login_failure", "Échec de connexion"
        LOCKOUT = "lockout", "Compte verrouillé"
        LOGOUT = "logout", "Déconnexion"
        TOTP_ENROLL = "totp_enroll", "A2F activée"
        TOTP_DISABLE = "totp_disable", "A2F désactivée"
        SECURITY_SETTINGS = "security_settings", "Paramètres sécurité"
        USER_CREATE = "user_create", "Création utilisateur"
        USER_UPDATE = "user_update", "Modification utilisateur"
        USER_TOGGLE = "user_toggle", "Activation/désactivation"
        BACKUP_EXPORT = "backup_export", "Export sauvegarde"
        BACKUP_IMPORT = "backup_import", "Import sauvegarde"
        STRIPE_CONFIG = "stripe_config", "Config Stripe"
        STRIPE_SYNC = "stripe_sync", "Sync Stripe"

    created_at = models.DateTimeField("date", default=timezone.now, db_index=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_events",
        verbose_name="acteur",
    )
    action = models.CharField("action", max_length=40, choices=Action, db_index=True)
    target = models.CharField("cible", max_length=255, blank=True)
    ip = models.GenericIPAddressField("IP", null=True, blank=True)
    user_agent = models.CharField("navigateur", max_length=400, blank=True)
    detail = models.TextField("détail", blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "événement d'audit"
        verbose_name_plural = "journal d'audit"

    def __str__(self):
        return f"{self.get_action_display()} — {self.created_at:%d/%m/%Y %H:%M}"


class LoginLockout(models.Model):
    """Suivi des échecs de connexion par identifiant (insensible à la casse)."""

    username = models.CharField(max_length=150, unique=True)
    failed_count = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "verrouillage de connexion"

    def __str__(self):
        return self.username

    @property
    def is_locked(self):
        return bool(self.locked_until and self.locked_until > timezone.now())
