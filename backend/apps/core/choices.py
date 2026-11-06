"""Choices shared by several apps."""

from django.db import models


class Language(models.TextChoices):
    """Languages for messages and the interface (D-21: English + Kannada first)."""

    ENGLISH = "en", "English"
    KANNADA = "kn", "Kannada"
