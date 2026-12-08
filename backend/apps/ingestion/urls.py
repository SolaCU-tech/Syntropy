from django.urls import path

from . import views

ws = "workspaces/<uuid:workspace_id>/"

urlpatterns = [
    path("onboarding/", views.OnboardingStartView.as_view(), name="onboarding-start"),
    path(f"{ws}onboarding/", views.OnboardingView.as_view(), name="onboarding"),
    path(f"{ws}source-files/", views.SourceFileListView.as_view(), name="source-files"),
    path(
        f"{ws}source-files/<uuid:file_id>/",
        views.SourceFileDetailView.as_view(),
        name="source-file",
    ),
    path(f"{ws}generation-jobs/", views.GenerationJobListView.as_view(), name="generation-jobs"),
    path(
        f"{ws}generation-jobs/<uuid:job_id>/",
        views.GenerationJobDetailView.as_view(),
        name="generation-job",
    ),
    path(
        f"{ws}generation-jobs/<uuid:job_id>/retry/",
        views.GenerationJobRetryView.as_view(),
        name="generation-job-retry",
    ),
    path(f"{ws}review/", views.ReviewView.as_view(), name="review"),
    path(f"{ws}review-items/resolve/", views.ReviewResolveView.as_view(), name="review-resolve"),
    path(f"{ws}activate/", views.ActivateView.as_view(), name="activate"),
    path(f"{ws}review/structure/", views.ReviewStructureView.as_view(), name="review-structure"),
]
