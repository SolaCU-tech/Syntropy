from django.contrib import admin
from django.urls import include, path, re_path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from apps.core.views import spa_index

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include("apps.accounts.urls")),
    path("api/", include("apps.core.urls")),
    path("api/", include("apps.tenancy.urls")),
    path("api/", include("apps.storage.urls")),
    path("api/", include("apps.sync.urls")),
    path("api/", include("apps.ingestion.urls")),
    path("api/", include("apps.notifications.urls")),
    path("api/", include("apps.query.urls")),
    path("api/", include("apps.reports.urls")),
    path("api/", include("apps.exports.urls")),
    path("api/", include("apps.changes.urls")),
    path("api/", include("apps.insights.urls")),
    path("api/", include("apps.ledgers.urls")),
    path("api/", include("apps.audit.urls")),
    path("api/", include("apps.ai.urls")),
    # django-allauth headless API: sign-up, email verification, password reset.
    path("api/allauth/", include("allauth.headless.urls")),
    # Where Google sends people back after sign-in: /api/accounts/google/login/callback/.
    path("api/accounts/", include("allauth.urls")),
    # Delivery reports (bounces, complaints) from the email provider.
    path("anymail/", include("anymail.urls")),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="api-docs"),
]

# Every other path is a route of the React app (/login, /w/<slug>/home ...), served from
# FRONTEND_DIST in production. In development Vite serves the app and this answers 404.
urlpatterns += [re_path(r"^(?!api/|admin/|anymail/|static/).*$", spa_index, name="spa")]
