from django.contrib import admin
from django.contrib.auth.views import LoginView, LogoutView
from django.urls import path

from offers.competencies import competencies, edit_example
from offers.clarifications import clarifications, edit_clarification
from offers.interview import interview
from offers.practice import practice
from offers.preferences import preferences
from offers.repositories import repositories, review_repository
from offers.cv import cv_offer_draft, cv_preview, cv_version, cv_versions, download_cv_version, save_cv_version
from offers.profile import cv_profile
from offers.profile_import import profile_import, review_import
from offers.technology_dashboard import technology_dashboard
from offers.views import (
    application_detail, application_list, application_offer_fit, home, import_offer, mark_application,
    pending_applications, save_interested_offer,
    search, search_offer_fit,
)

urlpatterns = [
    path("acceso/", LoginView.as_view(template_name="offers/login.html"), name="login"),
    path("salir/", LogoutView.as_view(), name="logout"),
    path("administracion/", technology_dashboard, name="technology_dashboard"),
    path("administracion/tecnologias/<int:pk>/", technology_dashboard, name="technology_edit"),
    path("admin/", admin.site.urls),
    path("", home, name="home"),
    path("explorar/", search, name="search"),
    path("ofertas/anadir/", import_offer, name="import_offer"),
    path("ofertas/<str:posting>/encaje/", search_offer_fit, name="search_offer_fit"),
    path("perfil/", cv_profile, name="cv_profile"),
    path("perfil/entrevista/", interview, name="interview"),
    path("perfil/repositorios/", repositories, name="repositories"),
    path("perfil/repositorios/<int:pk>/", review_repository, name="review_repository"),
    path("perfil/preferencias/", preferences, name="preferences"),
    path("perfil/preferencias/<int:pk>/", preferences, name="edit_preference"),
    path("perfil/aclaraciones/", clarifications, name="clarifications"),
    path("perfil/aclaraciones/<str:posting>/", edit_clarification, name="edit_clarification"),
    path("perfil/competencias/", competencies, name="competencies"),
    path("perfil/competencias/nuevo/", edit_example, name="new_example"),
    path("perfil/competencias/<int:pk>/", edit_example, name="edit_example"),
    path("perfil/importar/", profile_import, name="profile_import"),
    path("perfil/importar/<int:pk>/", review_import, name="review_import"),
    path("perfil-cv/", cv_profile),
    path("perfil-cv/vista-previa/", cv_preview, name="cv_preview"),
    path("perfil-cv/oferta/<str:posting>/", cv_offer_draft, name="cv_offer_draft"),
    path("perfil-cv/oferta/<str:posting>/guardar-version/", save_cv_version, name="save_cv_version"),
    path("perfil-cv/versiones/", cv_versions, name="cv_versions"),
    path("perfil-cv/versiones/<int:pk>/", cv_version, name="cv_version"),
    path("perfil-cv/versiones/<int:pk>/pdf/", download_cv_version, name="download_cv_version"),
    path("candidaturas/", application_list, name="application_list"),
    path("candidaturas/pendientes/", pending_applications, name="pending_applications"),
    path("candidaturas/interesa/<str:posting>/", save_interested_offer, name="save_interested_offer"),
    path("candidaturas/marcar/<str:posting>/", mark_application, name="mark_application"),
    path("candidaturas/<int:pk>/", application_detail, name="application_detail"),
    path("candidaturas/<int:pk>/practicar/", practice, name="practice"),
    path("candidaturas/<int:pk>/encaje/", application_offer_fit, name="application_offer_fit"),
]
