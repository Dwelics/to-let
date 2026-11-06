from django.urls import path

from apps.capture.api import TeamSignOutView
from apps.review import api

HOME = "review/homes/<str:listing_id>"

urlpatterns = [
    path("review/signin", api.ReviewSignInView.as_view(), name="review-signin"),
    path("review/signout", TeamSignOutView.as_view(), name="review-signout"),
    path("review/me", api.MeView.as_view(), name="review-me"),
    path("review/queue", api.QueueView.as_view(), name="review-queue"),
    path(HOME, api.HomeView.as_view(), name="review-home"),
    path(f"{HOME}/open", api.OpenView.as_view(), name="review-open"),
    path(f"{HOME}/approve", api.ApproveView.as_view(), name="review-approve"),
    path(f"{HOME}/send-back", api.SendBackView.as_view(), name="review-send-back"),
    path(f"{HOME}/reject", api.RejectView.as_view(), name="review-reject"),
    path(f"{HOME}/still-free", api.StillFreeView.as_view(), name="review-still-free"),
    path(f"{HOME}/rented", api.RentedView.as_view(), name="review-rented"),
    path(f"{HOME}/remove", api.RemoveView.as_view(), name="review-remove"),
    path(f"{HOME}/check", api.CheckView.as_view(), name="review-check"),
    path(f"{HOME}/owner-phone", api.OwnerPhoneView.as_view(), name="review-owner-phone"),
    path(
        f"{HOME}/media/<str:media_id>/<str:what>",
        api.MediaView.as_view(),
        name="review-media",
    ),
]
