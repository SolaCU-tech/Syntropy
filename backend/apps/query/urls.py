from django.urls import path

from .views import AskExamplesView, AskView, QueryView

urlpatterns = [
    path("workspaces/<uuid:workspace_id>/query/", QueryView.as_view(), name="query"),
    path("workspaces/<uuid:workspace_id>/ask/", AskView.as_view(), name="ask"),
    path(
        "workspaces/<uuid:workspace_id>/ask/examples/",
        AskExamplesView.as_view(),
        name="ask-examples",
    ),
]
