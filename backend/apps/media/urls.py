from django.urls import path

from apps.media import api

app_name = "media"

urlpatterns = [
    path("listings/<str:public_id>/media", api.ListingMediaView.as_view(), name="listing-media"),
    path("media/<str:public_id>/finish", api.MediaFinishView.as_view(), name="media-finish"),
    path("media/<str:public_id>", api.MediaItemView.as_view(), name="media-item"),
]
