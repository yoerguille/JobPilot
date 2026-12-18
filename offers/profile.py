import json
import re
from hashlib import sha256

from django import forms
from django.db import transaction
from django.forms import BaseInlineFormSet, inlineformset_factory
from django.forms.formsets import DELETION_FIELD_NAME
from django.http import HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from .automatic_fit import schedule_fits
from .evidence import examples
from .models import (
    Criteria, CVEducation, CVExperience, CVProfile, CVProject, ProfileDraft, ProfileProposal, ProfileSource,
    SearchSnapshot,
)
from .recommendations import recommended_matches


class CVProfileForm(forms.ModelForm):
    class Meta:
        model = CVProfile
        fields = [
            "full_name", "headline", "email", "phone", "location", "portfolio_url", "linkedin_url", "github_url",
            "summary", "skills", "languages", "additional_context",
        ]
        labels = {
            "full_name": "Nombre completo",
            "headline": "Título profesional",
            "email": "Correo electrónico",
            "phone": "Teléfono",
            "location": "Ubicación",
            "portfolio_url": "Enlace profesional",
            "linkedin_url": "Enlace a LinkedIn",
            "github_url": "Enlace a GitHub",
            "summary": "Resumen profesional",
            "skills": "Habilidades",
            "languages": "Idiomas y niveles",
            "additional_context": "README, CV o trayectoria",
        }
        help_texts = {
            "skills": "Escribe una habilidad por línea.",
            "languages": "Escribe un idioma y su nivel por línea, por ejemplo, Inglés B2.",
            "additional_context": (
                "Pega un README o cuenta tu trayectoria. Si es un proyecto en equipo, indica qué hiciste tú. "
                "El texto confirmado se usa para valorar ofertas, adaptar el CV y responder en el asistente con OpenAI."
            ),
        }
        widgets = {
            field: forms.Textarea(attrs={"rows": 5})
            for field in ("summary", "skills", "languages", "additional_context")
        }


class CVEntryFormSet(BaseInlineFormSet):
    def add_fields(self, form, index):
        super().add_fields(form, index)
        form.fields[DELETION_FIELD_NAME].label = "Eliminar esta entrada"


ExperienceFormSet = inlineformset_factory(
    CVProfile, CVExperience, fields=["role", "company", "period", "description"],
    formset=CVEntryFormSet,
    labels={"role": "Puesto", "company": "Empresa", "period": "Periodo", "description": "Descripción"},
    widgets={"description": forms.Textarea(attrs={"rows": 3})},
)
ProjectFormSet = inlineformset_factory(
    CVProfile, CVProject, fields=["name", "period", "description", "contribution", "technologies", "url"],
    formset=CVEntryFormSet,
    labels={
        "name": "Nombre del proyecto", "period": "Periodo", "description": "Contexto y problema resuelto",
        "contribution": "Tu aportación", "technologies": "Tecnologías que usaste",
        "url": "Enlace al código, demo o pruebas",
    },
    widgets={field: forms.Textarea(attrs={"rows": 3}) for field in ("description", "contribution", "technologies")},
)
EducationFormSet = inlineformset_factory(
    CVProfile, CVEducation, fields=["qualification", "institution", "period", "description"],
    formset=CVEntryFormSet,
    labels={"qualification": "Título o curso", "institution": "Centro", "period": "Periodo",
            "description": "Descripción"},
    widgets={"description": forms.Textarea(attrs={"rows": 3})},
)


# These stable section keys are shared by draft storage, the editor and future import proposals.
FIELDS = {
    "contact": ("full_name", "location", "email", "phone", "portfolio_url", "linkedin_url", "github_url"),
    "professional": ("headline", "summary"),
    "skills": ("skills",),
    "languages": ("languages",),
    "context": ("additional_context",),
}
COLLECTIONS = {
    "experience": (ExperienceFormSet, "role", "Añadir experiencia"),
    "projects": (ProjectFormSet, "name", "Añadir proyecto"),
    "education": (EducationFormSet, "qualification", "Añadir formación"),
}
SECTIONS = {
    "contact": ("Datos personales", "Nombre, ubicación y enlaces de contacto"),
    "professional": ("Resumen profesional", "Tu especialidad y el tipo de trabajo que haces"),
    "experience": ("Experiencia", "Puestos, responsabilidades y resultados"),
    "projects": ("Proyectos", "Qué construiste y cuál fue tu aportación"),
    "education": ("Formación", "Estudios, cursos y certificaciones"),
    "skills": ("Habilidades", "Herramientas y conocimientos que has utilizado"),
    "languages": ("Idiomas", "Idiomas y nivel de uso"),
    "context": ("Información adicional", "Notas para la IA, un README o tu trayectoria en texto libre"),
}


def profile_snapshot(profile):
    fields = {key: {name: getattr(profile, name) for name in names} for key, names in FIELDS.items()}
    for key in COLLECTIONS:
        fields[key] = list(getattr(profile, key).order_by("pk").values()) if profile.pk else []
    digest = sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()
    return fields, digest


def section_summary(key, values):
    if key in COLLECTIONS:
        names = [entry[COLLECTIONS[key][1]] for entry in values]
    elif key in ("skills", "languages"):
        names = [line.strip() for line in values[key].splitlines() if line.strip()]
    elif key == "context":
        return "Notas guardadas" if values["additional_context"] else ""
    else:
        return next((value for value in values.values() if value), "")[:95]
    shown = " · ".join(names[:3])
    return f"{shown} y {len(names) - 3} más" if len(names) > 3 else shown


def posted_sections(data, saved, previous):
    """Keep only editable fields. Partial and invalid input can still be resumed."""
    changes = previous.copy()
    for key, names in FIELDS.items():
        if not any(name in data for name in names):
            continue
        values = {name: data.get(name, saved[key][name]).replace("\r\n", "\n") for name in names}
        if values != {name: saved[key][name].replace("\r\n", "\n") for name in names}:
            changes[key] = values
        else:
            changes.pop(key, None)
    for key, (factory, _, _) in COLLECTIONS.items():
        if f"{key}-TOTAL_FORMS" not in data:
            continue
        allowed = "|".join(factory.form.base_fields)
        pattern = re.compile(rf"{key}-(?:TOTAL_FORMS|INITIAL_FORMS|[0-9]+-(?:id|DELETE|{allowed}))")
        values = {name: value.replace("\r\n", "\n") for name, value in data.items() if pattern.fullmatch(name)}
        initial = [str(row["id"]) for row in saved[key]]
        if (values.get(f"{key}-INITIAL_FORMS") != str(len(initial))
                or not values[f"{key}-TOTAL_FORMS"].isdecimal()
                or len(values[f"{key}-TOTAL_FORMS"]) > 4
                or not len(initial) <= int(values[f"{key}-TOTAL_FORMS"]) <= factory.max_num
                or any(values.get(f"{key}-{i}-id") != pk for i, pk in enumerate(initial))):
            raise ValueError("Invalid collection identity")
        changes[key] = values
    return changes


def editors(profile, changes, saved, target=None):
    blocks = {}
    for key, (title, hint) in SECTIONS.items():
        data = changes.get(key)
        block = {"key": key, "title": title, "hint": hint, "summary": section_summary(key, saved[key])}
        if key in COLLECTIONS:
            factory, heading, block["add_label"] = COLLECTIONS[key]
            block["entry_label"] = {"projects": "Proyecto", "experience": "Experiencia", "education": "Formación"}[key]
            formset = factory(data, instance=profile, prefix=key)
            if data is None:
                formset.extra = 0 if saved[key] else 1
            if data is not None and not formset.has_changed():
                changes.pop(key)
            for entry in formset:
                entry.heading = entry[heading].value() or ""
                entry.expanded = not entry.instance.pk or (entry.is_bound and entry.has_changed())
            block["formset"] = formset
        else:
            form = CVProfileForm(saved[key] if key == target and data is None else data, instance=profile)
            form.fields = {name: form.fields[name] for name in FIELDS[key]}
            block["form"] = form
        block["pending"] = key in changes
        blocks[key] = block
    return blocks


def publish(profile, blocks, selected):
    """Validate all selected sections before writing any confirmed data."""
    changed = False
    invalid = False
    for key in selected:
        block = blocks[key]
        editor = block.get("form") or block["formset"]
        if not editor.is_valid():
            block["invalid"] = True
            invalid = True
        if key == "contact":
            changed |= "location" in editor.changed_data
        else:
            changed |= editor.has_changed()
    if invalid:
        return False, False
    profile.pk = 1
    profile.save()
    for key in selected:
        if key in COLLECTIONS:
            blocks[key]["formset"].save()
    return True, changed


def refresh_recommendations(criteria):
    snapshot = SearchSnapshot.objects.filter(pk=1).first()
    if snapshot and snapshot.data["criteria"] == [criteria.keywords, criteria.location, criteria.modality]:
        recommended, _ = recommended_matches(snapshot.data["matches"])
        schedule_fits(recommended, criteria.auto_fit_limit)


def draft_version(baseline, draft):
    return baseline + (draft.updated_at.isoformat() if draft else "")


@require_http_methods(["GET", "POST"])
@transaction.atomic
def cv_profile(request):
    profile = CVProfile.objects.filter(pk=1).first() or CVProfile()
    saved, baseline = profile_snapshot(profile)
    draft = ProfileDraft.objects.filter(owner=request.user).first()
    changes = draft.sections.copy() if draft else {}
    criteria = Criteria.objects.filter(pk=1).first()
    limit = criteria.auto_fit_limit if criteria else 0
    stale = draft and draft.baseline != baseline
    version = draft_version(baseline, draft)
    action = request.POST.get("action", "save")
    origin = request.POST.get("example_origin")
    if origin:
        action = "examples"
    target = request.POST.get("section")
    reset = request.POST.get("reset_section")
    if request.method == "POST":
        if request.POST.get("version") != version or (stale and action != "discard"):
            message = "El perfil ha cambiado. Vuelve atrás y copia tus cambios antes de recargar la página."
            if action == "autosave":
                return JsonResponse({"error": message}, status=409)
            return HttpResponse(message, status=409, content_type="text/plain; charset=utf-8")
        if action == "discard":
            if draft:
                draft.delete()
            return redirect("cv_profile")
        if (action not in {"save", "draft", "autosave", "import", "examples", "interview", "clarifications",
                           "preferences", "repositories"}
                or (target and target not in SECTIONS)
                or (reset and reset not in SECTIONS)):
            return HttpResponseBadRequest("Acción de perfil no válida.")
        try:
            changes = posted_sections(request.POST, saved, changes)
        except ValueError:
            return HttpResponseBadRequest("Comprueba los bloques del perfil y vuelve a cargar la página.")
        if reset:
            changes.pop(reset, None)
            action = "draft"
    if not profile.pk and not changes and not target and action == "save" and request.method == "POST":
        target = "contact"
    blocks = editors(profile, changes, saved, target)
    if request.method == "POST":
        valid, changed = True, False
        if action == "save":
            selected = [target] if target else list(changes)
            valid, changed = publish(profile, blocks, selected)
            if valid:
                ProfileSource.objects.filter(creator=request.user, profile=None).update(profile=profile)
                for key in selected:
                    changes.pop(key, None)
                _, baseline = profile_snapshot(profile)
        if changes:
            draft, _ = ProfileDraft.objects.update_or_create(
                owner=request.user, defaults={"sections": changes, "baseline": baseline},
            )
        elif draft:
            draft.delete()
            draft = None
        version = draft_version(baseline, draft)
        if action == "autosave":
            return JsonResponse({"version": version, "pending": list(changes)})
        if action == "import":
            return redirect("profile_import")
        if action in {"interview", "clarifications", "preferences", "repositories"}:
            return redirect(action)
        if action == "examples":
            if origin:
                return redirect(reverse("new_example", query={"origin": origin}))
            return redirect("competencies")
        if valid:
            if changed and limit:
                transaction.on_commit(lambda: refresh_recommendations(criteria))
            flag = "guardado" if action == "save" else "borrador"
            return redirect(reverse("cv_profile", query={flag: "1"}))

    name = saved["contact"]["full_name"]
    items = examples(profile) if request.method == "GET" else []
    return render(request, "offers/cv_profile.html", {
        "profile": {"full_name": name, "headline": saved["professional"]["headline"]},
        "initials": "".join(word[0].upper() for word in name.split()[:2]),
        "auto_fit_limit": limit, "blocks": blocks, "version": version,
        "pending": len(changes), "stale": stale, "has_profile": bool(profile.pk),
        "preference_count": profile.preferences.count() if profile.pk else 0,
        "example_count": len(items), "review_count": sum(not item.active for item in items),
        "suggestions": ProfileProposal.objects.filter(
            source__creator=request.user, source__kind="cv", state=ProfileProposal.State.PENDING,
        ).count(),
        "saved": request.GET.get("guardado") == "1" and request.method == "GET",
        "invalid": request.method == "POST",
    })
