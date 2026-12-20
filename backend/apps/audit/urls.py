from django.urls import path

from .views import ActivityView

urlpatterns = [
    path("workspaces/<uuid:workspace_id>/activity/", ActivityView.as_view(), name="activity"),
]
