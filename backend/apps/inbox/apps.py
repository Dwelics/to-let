from django.apps import AppConfig


class InboxConfig(AppConfig):
    """What people send us from the website: reports about a home (P4-I08) and owners asking us
    to call them to list a home (P4-I09 trimmed, P4-I15). Both wait in the back office."""

    name = "apps.inbox"
    label = "inbox"
    verbose_name = "Reports and owners to call"
