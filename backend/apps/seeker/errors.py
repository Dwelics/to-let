"""Friendly error pages in the seeker website's look (ADR-0010): "We can't find this page" (404),
"Sorry, this page did not open" (500) and "Please try again" (a form that was open too long:
its safety check, 403). English and Kannada, no script, one way on.

The API (/api/...) keeps answering JSON. The 500 page uses nothing that could fail again: no
database, no session, only the copy deck's words and our stylesheet.
"""

from __future__ import annotations

from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.template import loader
from django.utils.http import url_has_allowed_host_and_scheme

from apps.core.words import DEFAULT_LANGUAGE, LANGUAGES, t
from apps.seeker.views import LANG_COOKIE, _finish, choose_language, common_words


def _language(request: HttpRequest) -> str:
    lang = request.GET.get("lang") or request.COOKIES.get(LANG_COOKIE) or DEFAULT_LANGUAGE
    return lang if lang in LANGUAGES else DEFAULT_LANGUAGE


def page_not_found(request: HttpRequest, exception=None) -> HttpResponse:
    if request.path.startswith("/api/"):
        return JsonResponse({"error": "not_found"}, status=404)
    lang, chosen = choose_language(request)
    context = common_words(request, lang)
    context.update(
        title=t("seeker.lost.title", lang),
        body=t("seeker.lost.body", lang),
        go=t("seeker.see_free", lang),
        go_href="/",
        screen="E-404",
    )
    response = render(request, "seeker/error.html", context, status=404)
    return _finish(request, response, lang, chosen)


def server_error(request: HttpRequest) -> HttpResponse:
    if request.path.startswith("/api/"):
        return JsonResponse({"error": "server"}, status=500)
    lang = _language(request)
    html = loader.get_template("seeker/error500.html").render(
        {
            "lang": lang,
            "title": t("seeker.broken.title", lang),
            "body": t("error.server", lang),
            "again": t("common.try_again", lang),
        }
    )
    return HttpResponse(html, status=500)


def csrf_failure(request: HttpRequest, reason: str = "") -> HttpResponse:
    """A form sent after its page was open too long (or from somewhere else): say so and go back."""
    lang, chosen = choose_language(request)
    back = request.headers.get("Referer", "")
    if not url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}):
        back = "/"
    context = common_words(request, lang)
    context.update(
        title=t("seeker.again.title", lang),
        body=t("seeker.again.body", lang),
        go=t("seeker.again.back", lang),
        go_href=back,
        screen="E-403",
    )
    response = render(request, "seeker/error.html", context, status=403)
    return _finish(request, response, lang, chosen)
