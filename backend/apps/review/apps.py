from django.apps import AppConfig


class ReviewConfig(AppConfig):
    """The simple review screen for reviewers (task P3-I11, the F5 designs): the page at
    /review/ and its API under /api/v1/review/. No models of its own."""

    name = "apps.review"
    label = "review"
    verbose_name = "Simple review"
