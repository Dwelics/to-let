from django.urls import path

from apps.capture import api

urlpatterns = [
    path("team/signin", api.TeamSignInView.as_view(), name="team-signin"),
    path("team/signout", api.TeamSignOutView.as_view(), name="team-signout"),
    path("team/me", api.TeamMeView.as_view(), name="team-me"),
    path("team/areas", api.AreasView.as_view(), name="team-areas"),
    path("team/drafts", api.DraftListView.as_view(), name="team-drafts"),
    path("team/drafts/<uuid:client_ref>", api.DraftView.as_view(), name="team-draft"),
    path(
        "team/drafts/<uuid:client_ref>/consents",
        api.ConsentView.as_view(),
        name="team-draft-consents",
    ),
    path(
        "team/drafts/<uuid:client_ref>/availability",
        api.AvailabilityView.as_view(),
        name="team-draft-availability",
    ),
    path(
        "team/drafts/<uuid:client_ref>/fix-voice",
        api.FixVoiceView.as_view(),
        name="team-draft-fix-voice",
    ),
    path(
        "team/drafts/<uuid:client_ref>/media-links",
        api.MediaLinksView.as_view(),
        name="team-draft-media-links",
    ),
    path(
        "team/drafts/<uuid:client_ref>/submit",
        api.SubmitView.as_view(),
        name="team-draft-submit",
    ),
]
