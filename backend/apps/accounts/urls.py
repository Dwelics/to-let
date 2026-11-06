from django.urls import path

from apps.accounts import api

app_name = "accounts"

urlpatterns = [
    path("auth/otp/request", api.OtpRequestView.as_view(), name="otp-request"),
    path("auth/otp/verify", api.OtpVerifyView.as_view(), name="otp-verify"),
    path("auth/token/refresh", api.TokenRefreshView.as_view(), name="token-refresh"),
    path("auth/logout", api.LogoutView.as_view(), name="logout"),
    path("me", api.MeView.as_view(), name="me"),
    path("me/delete", api.DeleteAccountView.as_view(), name="me-delete"),
]
