"""Root URL configuration: JSON API + Vite SPA catch-all."""

from django.urls import path, re_path

from api import views

urlpatterns = [
    path("api/health", views.health, name="api-health"),
    path("api/csrf", views.get_csrf, name="api-csrf"),
    path("api/companies", views.companies, name="api-companies"),
    path("api/company/suggest", views.company_suggest, name="api-company-suggest"),
    path("api/company", views.company, name="api-company"),
    path("api/company/verify", views.company_verify, name="api-company-verify"),
    path("api/company/certificates", views.company_certificates, name="api-company-certificates"),
    path("api/director/suggest", views.director_suggest, name="api-director-suggest"),
    path("api/director/companies", views.director_companies, name="api-director-companies"),
    path("api/startup/validate", views.startup_validate, name="api-startup-validate"),
    # Everything that is not an /api/... route is handled by the SPA.
    re_path(r"^(?P<route>(?!api/).*)$", views.spa, name="spa"),
]
