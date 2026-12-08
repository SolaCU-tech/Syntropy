from django.urls import path

from .views import QueryView

urlpatterns = [
    path("workspaces/<uuid:workspace_id>/query/", QueryView.as_view(), name="query"),
]
