from django.urls import path

from .views import AIUsageView

urlpatterns = [
    path("workspaces/<uuid:workspace_id>/ai-usage/", AIUsageView.as_view(), name="ai-usage"),
]
