"""Prepare a server for To-Let (ADR-0010 D-58): writes scripts/deploy/.env with fresh random
secrets for the domain and the mode you choose. Python 3 standard library only.

    python3 scripts/deploy/setup.py                       asks the questions
    python3 scripts/deploy/setup.py --domain homes.example.in --mode production
    python3 scripts/deploy/setup.py --domain 203.0.113.7.sslip.io --mode demo

Modes:
  demo        a public showcase: sample homes, one-tap sign-in on /demo/ (with the demo key),
              no real SMS or WhatsApp. Works at once.
  production  the real pilot: real accounts and passwords, real SMS and WhatsApp. It starts
              only after you add the provider keys and the privacy notice (README.md).

It never prints a secret and never overwrites an existing .env (unless --force: then the old
database and storage volumes keep their OLD passwords - wipe them first).
"""

from __future__ import annotations

import argparse
import os
import re
import secrets
import string
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TARGET = HERE / ".env"
ALPHABET = string.ascii_letters + string.digits
DOMAIN = re.compile(
    r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}$|^localhost$"
)


def random_value(length: int) -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(length))


def ask(question: str, default: str = "") -> str:
    shown = f" [{default}]" if default else ""
    answer = input(f"{question}{shown}: ").strip()
    return answer or default


def values_for(domain: str, mode: str) -> list[tuple[str, str, str]]:
    """(key, value, comment) rows for the .env file."""
    demo = mode == "demo"
    rows = [
        ("TOLET_DOMAIN", domain, "The site's address; Caddy gets its HTTPS certificate for it."),
        ("DJANGO_ENV", mode, "demo = a public showcase; production = the real pilot."),
        ("DJANGO_DEBUG", "false", ""),
        ("DJANGO_SECRET_KEY", random_value(64), ""),
        (
            "DJANGO_ADMIN_URL",
            f"office-{random_value(10).lower()}/",
            "The back office's address (keep it private).",
        ),
        (
            "PII_ENCRYPTION_KEYS",
            random_value(48),
            "LOSE THIS AND YOU LOSE THE PHONE NUMBERS: keep a copy of this file somewhere safe.",
        ),
        ("PII_HASH_KEY", random_value(48), "Never change it once real data exists."),
        ("POSTGRES_DB", "tolet", ""),
        ("POSTGRES_USER", "tolet", ""),
        ("POSTGRES_PASSWORD", random_value(40), ""),
        ("S3_ACCESS_KEY_ID", random_value(20), "The storage's own keys (the storage container)."),
        ("S3_SECRET_ACCESS_KEY", random_value(40), ""),
        ("S3_MEDIA_BUCKET", "tolet-media", ""),
        ("S3_REGION", "us-east-1", ""),
        ("TOLET_DEMO", "1" if demo else "0", "Demo mode: sample homes and one-tap sign-in."),
    ]
    if demo:
        rows += [
            (
                "DEMO_KEY",
                random_value(24),
                "Share /demo/?key=<this> with the people who may try the team's screens.",
            ),
            ("PRIVACY_NOTICE_VERSION", "dev-draft-0", "A demo may use the draft notice."),
        ]
    else:
        rows += [
            (
                "PRIVACY_NOTICE_VERSION",
                "",
                "REQUIRED: the published privacy notice's version, after your lawyer's check.",
            ),
            (
                "OTP_SENDER_BACKEND",
                "apps.accounts.otp.Msg91OtpSender",
                "Phone codes by SMS (MSG91).",
            ),
            ("MSG91_AUTH_KEY", "", "REQUIRED: from your MSG91 account."),
            ("MSG91_OTP_TEMPLATE_ID", "", "REQUIRED: your DLT-approved OTP template's id."),
            ("MSG91_OTP_TEMPLATE_ID_KN", "", "Optional: the Kannada template's id."),
            (
                "OUTBOX_SENDER_BACKEND",
                "apps.outbox.senders.WhatsAppCloudSender",
                "Messages by WhatsApp (Meta's Cloud API).",
            ),
            ("WHATSAPP_PHONE_NUMBER_ID", "", "REQUIRED: from Meta's WhatsApp Manager."),
            ("WHATSAPP_ACCESS_TOKEN", "", "REQUIRED: a permanent system-user token."),
            ("WHATSAPP_TEMPLATES", "", "REQUIRED: the approved templates as JSON (README.md)."),
            ("WHATSAPP_APP_SECRET", "", "Your Meta app's secret: checks the replies' signature."),
            ("WHATSAPP_VERIFY_TOKEN", random_value(24), "Type this into Meta's webhook settings."),
            (
                "DJANGO_MAILER_BACKEND",
                "django.core.mail.backends.smtp.EmailBackend",
                "Email for staff (password resets).",
            ),
            ("DJANGO_EMAIL_HOST", "", "REQUIRED: your mail server, e.g. smtp.zoho.in"),
            ("DJANGO_EMAIL_USER", "", ""),
            ("DJANGO_EMAIL_PASSWORD", "", ""),
            ("DJANGO_EMAIL_FROM", f"To-Let <noreply@{domain}>", ""),
            ("SEEKER_HELP_PHONE", "", "Your team's help number, e.g. +919876543210."),
            (
                "DJANGO_SECURE_HSTS_SECONDS",
                "3600",
                "Raise to 31536000 once HTTPS has worked for a week.",
            ),
        ]
    return rows


def render(rows: list[tuple[str, str, str]]) -> str:
    lines = [
        "# Made by scripts/deploy/setup.py. Secrets: never commit, never share; keep a copy safe.",
        "",
    ]
    for key, value, comment in rows:
        if comment:
            lines.append(f"# {comment}")
        lines.append(f"{key}={value}")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--domain", help="the site's domain, or <server IP>.sslip.io")
    parser.add_argument("--mode", choices=["demo", "production"])
    parser.add_argument("--force", action="store_true", help="replace an existing .env")
    args = parser.parse_args()

    if TARGET.exists() and not args.force:
        print(f"{TARGET} already exists - nothing changed (use --force to replace it).")
        return 1
    domain = (
        (
            args.domain
            or ask("The site's domain (or <this server's IP>.sslip.io, e.g. 203.0.113.7.sslip.io)")
        )
        .strip()
        .lower()
    )
    if not DOMAIN.match(domain):
        print(f"'{domain}' is not a domain name.")
        return 2
    mode = args.mode or ask("Mode: demo or production", "demo")
    if mode not in ("demo", "production"):
        print("Mode must be demo or production.")
        return 2
    TARGET.write_text(render(values_for(domain, mode)), encoding="utf-8", newline="\n")
    os.chmod(TARGET, 0o600)
    print(f"Wrote {TARGET} (only you can read it). Keep a copy of it somewhere safe.")
    print()
    print("Next:")
    print("  docker compose -f scripts/deploy/compose.yml up -d --build --wait")
    print(f"  then open https://{domain}/")
    if mode == "demo":
        print(f"  the team's screens: https://{domain}/demo/?key=<DEMO_KEY from the .env file>")
    else:
        print("  first fill in every REQUIRED line of the .env file (README.md, 'Production').")
        print("  then the first back-office account:")
        print("  docker compose -f scripts/deploy/compose.yml exec web \\")
        print("      python manage.py createsuperuser")
    return 0


if __name__ == "__main__":
    sys.exit(main())
