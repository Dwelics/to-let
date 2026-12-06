"""Top-level URL routes."""

from django.conf import settings
from django.contrib import admin
from django.urls import include, path

from apps.accounts.staff_signin import AdminSignInForm
from apps.capture import views as team_views
from apps.core import views as core_views
from apps.demo import phone as demo_phone
from apps.demo import views as demo_views
from apps.inbox import views as inbox_views
from apps.outbox import webhook as whatsapp
from apps.posting import views as post_views
from apps.review import views as review_views
from apps.seeker import area_views, info_views, phone_views, watch_views
from apps.seeker import views as seeker_views

# The Django admin is the team's ops console (P3-I07, ADR-0006).
admin.site.site_header = "To-Let ops console"
admin.site.site_title = "To-Let ops console"
admin.site.index_title = "Ops console"
# Its sign-in shares the team pages' guess limits (P3-I19).
admin.site.login_form = AdminSignInForm

# Friendly error pages in the website's look (ADR-0010); the API keeps its JSON.
handler404 = "apps.seeker.errors.page_not_found"
handler500 = "apps.seeker.errors.server_error"

urlpatterns = [
    # The seeker website starts here: homes as reels you swipe (ADR-0010 D-53).
    path("", watch_views.watch_page, name="seeker-watch"),
    path("healthz", core_views.healthz, name="healthz"),
    path("readyz", core_views.readyz, name="readyz"),
    # JSON API for the app and the website (contract: docs/data-model-v1.md §6).
    path("api/v1/", include("apps.accounts.urls")),
    path("api/v1/", include("apps.media.urls")),
    path("api/v1/", include("apps.capture.urls")),
    path("api/v1/", include("apps.review.urls")),
    # The team's offline phone app (P3-I10, ADR-0007): the page, its service worker, manifest.
    path("team/", team_views.team_app, name="team-app"),
    path("team/sw.js", team_views.team_service_worker, name="team-sw"),
    path("team/manifest.webmanifest", team_views.team_manifest, name="team-manifest"),
    # The simple review screen for reviewers (P3-I11, F5 designs).
    path("review/", review_views.review_app, name="review-app"),
    # The seeker website (P4, ADR-0009): search (P4-I02, F2-01/02/03/10) and a home's page
    # (P4-I01, F2-04/F2-05), shared on WhatsApp. The map's address before a home's.
    path("find/", seeker_views.find, name="seeker-find"),
    path("find/more/", seeker_views.find_more, name="seeker-find-more"),
    # The place box (D-68): areas and PIN codes while typing; the area of a phone's point.
    path("areas/", area_views.suggest, name="seeker-areas"),
    path("areas/here/", area_views.here, name="seeker-area-here"),
    path("homes/", seeker_views.results, name="seeker-results"),
    path("homes/map/", seeker_views.results_map, name="seeker-map"),
    path("homes/<slug:public_id>/", seeker_views.home, name="seeker-home"),
    # The phone code -> the owner's number (P4-I04, F2-06…F2-09) and "Tell me when one comes"
    # (P4-I14): forms to our own address, CSRF-checked; nothing here is cached.
    path("homes/<slug:public_id>/contact/", phone_views.contact_phone, name="seeker-contact"),
    # Report a problem with a home (P4-I08) and owners asking us to call (P4-I15).
    path("homes/<slug:public_id>/report/", inbox_views.report, name="seeker-report"),
    path("list-your-home/", inbox_views.list_home, name="owner-list"),
    path(
        "homes/<slug:public_id>/contact/code/",
        phone_views.contact_code,
        name="seeker-contact-code",
    ),
    path("tell-me/", phone_views.tell_me, name="seeker-tell-me"),
    path("tell-me/phone/", phone_views.tell_me_phone, name="seeker-tell-me-phone"),
    path("tell-me/code/", phone_views.tell_me_code, name="seeker-tell-me-code"),
    path("my-searches/", phone_views.my_searches, name="seeker-my-searches"),
    path(
        "my-searches/<slug:public_id>/stop/",
        phone_views.stop_search,
        name="seeker-stop-search",
    ),
    # What is around the pilot area and its parts: public places from OpenStreetMap (D-52).
    # Saved homes, kept in the visitor's own browser: no account (ADR-0010 D-54).
    path("saved/", watch_views.saved_list, name="seeker-saved"),
    path("saved/<slug:public_id>/", watch_views.save, name="seeker-save"),
    path("homes/<slug:public_id>/seen/", watch_views.seen_reel, name="seeker-seen"),
    # The pages trust needs, and the seeker's own account (P4-I12).
    path("privacy/", info_views.privacy, name="seeker-privacy"),
    path("terms/", info_views.terms, name="seeker-terms"),
    path("safety/", info_views.safety, name="seeker-safety"),
    path("grievance/", info_views.grievance, name="seeker-grievance"),
    path("help/", info_views.help_page, name="seeker-help"),
    path("me/", info_views.account, name="seeker-account"),
    path("me/sign-out/", info_views.sign_out, name="seeker-sign-out"),
    path("me/delete/", info_views.delete, name="seeker-delete"),
    # What happened after a call (P4-I05).
    path("me/called/", info_views.called, name="seeker-called"),
    path("chats/", info_views.chats, name="seeker-chats"),
    path("me/called/<slug:public_id>/", info_views.answer_call, name="seeker-answer-call"),
    path("around/", seeker_views.around_area, name="seeker-around"),
    path("around/<slug:area>/", seeker_views.around_area, name="seeker-around-area"),
    # Post a home: the owner, or a tenant or neighbour who shares it (ADR-0011).
    path("post/", post_views.start, name="post-start"),
    path("premium/", post_views.premium, name="premium"),
    path("post/phone/", post_views.phone, name="post-phone"),
    path("post/code/", post_views.code, name="post-code"),
    path("post/new/", post_views.new, name="post-new"),
    path("post/<slug:public_id>/", post_views.status, name="post-status"),
    path("post/<slug:public_id>/video/", post_views.video, name="post-video"),
    path("post/<slug:public_id>/media/", post_views.media_start, name="post-media"),
    path("post/<slug:public_id>/sample/", post_views.sample, name="post-sample"),
    path(
        "post/<slug:public_id>/media/<slug:media_id>/done/",
        post_views.media_done,
        name="post-media-done",
    ),
    path("post/<slug:public_id>/finish/", post_views.finish, name="post-finish"),
    path("post/<slug:public_id>/edit/", post_views.edit, name="post-edit"),
    # Demo mode only (ADR-0010 D-55): everyone on one page, one-tap sign-in (404 otherwise).
    path("demo/", demo_views.try_page, name="demo-try"),
    path("demo/sign-in/<slug:role>/", demo_views.sign_in, name="demo-sign-in"),
    path("demo/tour/reset/", demo_views.tour_reset, name="demo-tour-reset"),
    path("demo/tour/<slug:step>/", demo_views.tour_go, name="demo-tour"),
    # The owner's phone: our WhatsApp messages and the owner's answers (ADR-0011).
    path("demo/phone/", demo_phone.phone, name="demo-phone"),
    path("demo/phone/answer/", demo_phone.answer, name="demo-phone-answer"),
    # What owners and seekers send us on WhatsApp (P4-I06): signed by Meta, else refused.
    path("hooks/whatsapp/", whatsapp.whatsapp_webhook, name="whatsapp-webhook"),
    path("robots.txt", seeker_views.robots_txt, name="robots-txt"),
    path(settings.ADMIN_URL, admin.site.urls),
]
