from django import template
from django.urls import reverse

from offers.models import Application, ApplicationStatus

register = template.Library()


@register.simple_tag(takes_context=True)
def workspace(context):
    request = context["request"]
    route = request.resolver_match.url_name
    active = "cv_profile"
    if route in ("home", "search", "search_offer_fit"):
        active = "recommended" if request.GET.get("resultados") == "recomendadas" else (
            "search" if route != "home" or "resultados" in request.GET else "home"
        )
    elif route == "practice":
        active = "pending_applications" if context.get("pending") else "application_list"
    elif route in ("application_list", "application_detail", "pending_applications", "application_offer_fit", "import_offer"):
        active = "application_list" if route == "application_list" or (
            route == "application_detail" and not context.get("pending")
        ) else "pending_applications"
    elif route in ("cv_versions", "cv_version", "cv_preview", "cv_offer_draft"):
        active = "cv_versions"
    elif route in ("technology_dashboard", "technology_edit"):
        active = "technology_dashboard"

    name = request.user.get_full_name() or request.user.get_username() or "Mi perfil"
    saved = context.get("saved_count")
    if saved is None:
        saved = Application.objects.filter(status=ApplicationStatus.INTERESTED).count()
    items = [
        ("home", "Inicio", "home", None),
        ("search", "Explorar", "compass", None),
        ("recommended", "Recomendadas", "stars", context.get("recommended_count")),
        ("pending_applications", "Guardadas", "save", saved),
        ("application_list", "Candidaturas", "work", None),
        ("cv_profile", "Mi perfil", "user", None),
        ("cv_versions", "Mis CV", "file", None),
    ]
    links = []
    for key, label, icon, count in items:
        url = reverse("search", query={"resultados": "recomendadas"}) if key == "recommended" else reverse(key)
        links.append({"url": url, "label": label, "icon": icon, "count": count, "active": key == active})
    return {
        "links": links, "name": name, "initials": "".join(word[0] for word in name.split()[:2]).upper(),
        "title": next((link["label"] for link in links if link["active"]), "Administración"),
    }
