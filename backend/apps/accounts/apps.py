from django.apps import AppConfig


class AccountsConfig(AppConfig):
    """Users, phone-OTP login, app tokens and account deletion (ADR-0003)."""

    name = "apps.accounts"
    verbose_name = "Accounts"
