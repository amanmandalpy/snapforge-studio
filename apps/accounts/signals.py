"""Automatic profile & API token creation signals."""

from django.conf import settings
from django.db.models.signals import post_save
from django.dispatch import receiver
from rest_framework.authtoken.models import Token

from .models import UserPreferences


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def create_user_assets(sender, instance, created, **kwargs):
    """Ensure every user has UserPreferences and an Extension API Token."""
    if created:
        UserPreferences.objects.get_or_create(user=instance)
        Token.objects.get_or_create(user=instance)
