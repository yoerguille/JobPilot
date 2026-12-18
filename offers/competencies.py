"""Edit one example and its skill-specific limits as a single confirmed change."""

from hashlib import sha256

from django import forms
from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from .evidence import TECHNOLOGIES, competency_summary, examples
from .github_repository import canonical_url
from .models import (
    Competency, CompetencyEvidence, Criteria, CVProfile, Evidence, InterviewAnswer, ProfileCompetency, ProfileSource,
    ProfileProposal, after_period, competency_key, example_source_label, validate_partial_date,
)
from .profile import profile_snapshot, refresh_recommendations
from .repositories import sources as repository_sources


SOURCES = {"experience": "experience", "projects": "project", "education": "education"}
DETAILS = ("practice", "task", "limits", "confidence", "last_used")


class ExampleForm(forms.ModelForm):
    origin = forms.ChoiceField(label="¿Dónde lo hiciste?")

    class Meta:
        model = Evidence
        fields = ["origin", "action", "contribution", "outcome", "period", "started", "ended", "ongoing", "visibility"]
        widgets = {
            "action": forms.Textarea(attrs={"rows": 3, "placeholder": "Ej. Creé una consulta SQL para detectar pagos duplicados."}),
            "contribution": forms.Textarea(attrs={"rows": 2}),
            "outcome": forms.Textarea(attrs={"rows": 2}),
            "started": forms.TextInput(attrs={"placeholder": "2023"}),
            "ended": forms.TextInput(attrs={"placeholder": "2024-06"}),
            "visibility": forms.RadioSelect,
        }

    def __init__(self, *args, profile, from_repository=False, **kwargs):
        super().__init__(*args, **kwargs)
        if from_repository:
            self.fields["personal_work"] = forms.BooleanField(
                label="Confirmo que realicé la tarea descrita y he distinguido mi aportación de la del equipo.",
                error_messages={"required": "Confirma tu aportación antes de añadir este ejemplo."},
            )
        self.origins = {"personal": (None, None)}
        choices = [("personal", "Ejemplo personal sin vincular")]
        if profile.pk:
            for section, field in SOURCES.items():
                for row in getattr(profile, section).order_by("pk"):
                    key = f"{section}:{row.pk}"
                    self.origins[key] = (field, row)
                    label = example_source_label(row)
                    choices.append((key, f"{label} · {row.period}" if row.period else label))
                    if getattr(self.instance, field + "_id") == row.pk:
                        self.initial["origin"] = key
        if self.instance.source_digest and not self.instance.source:
            choices.insert(0, ("", "Elige un nuevo origen"))
        self.fields["origin"].choices = choices

    def clean_origin(self):
        key = self.cleaned_data["origin"]
        field, row = self.origins[key]
        for name in SOURCES.values():
            setattr(self.instance, name, row if name == field else None)
        return key


class SkillForm(forms.Form):
    name = forms.CharField(label="Competencia", max_length=100, widget=forms.TextInput(
        attrs={"list": "known-competencies", "placeholder": "Ej. SQL", "autocomplete": "off"},
    ))
    kind = forms.ChoiceField(label="Tipo", choices=Competency.Kind.choices, initial=Competency.Kind.TECHNOLOGY)
    practice = forms.ChoiceField(label="¿Con qué autonomía?", choices=[
        ("", "Elige una opción"), *CompetencyEvidence.Practice.choices,
    ])
    task = forms.CharField(label="Tarea concreta con esta competencia", required=False, max_length=400)
    limits = forms.CharField(label="¿Qué quedó fuera de tu responsabilidad?", required=False, max_length=400)
    confidence = forms.ChoiceField(label="¿Cómo puedes respaldarlo?", required=False, choices=[
        ("", "Sin indicar"), *CompetencyEvidence.Confidence.choices,
    ])
    last_used = forms.CharField(label="Último uso en este ejemplo", required=False,
                                validators=[validate_partial_date], widget=forms.TextInput(
                                    attrs={"placeholder": "2024 o 2024-06"}))

    def clean(self):
        data = super().clean()
        if "name" in data:
            name = " ".join(data["name"].split())
            if not competency_key(name):
                self.add_error("name", "Escribe el nombre de la competencia.")
                return data
            tech = TECHNOLOGIES.get(competency_key(name)) if data.get("kind") == Competency.Kind.TECHNOLOGY else None
            data["name"] = tech["name"] if tech else name
            data["aliases"] = tech["aliases"] if tech else []
        return data


class SkillForms(forms.BaseFormSet):
    def __init__(self, *args, example, **kwargs):
        super().__init__(*args, **kwargs)
        self.example = example

    def clean(self):
        super().clean()
        if any(self.errors):
            return
        seen = set()
        for form in self.forms:
            data = form.cleaned_data
            if not data or data.get("DELETE"):
                continue
            key = data["kind"], competency_key(data["name"])
            if key in seen:
                raise forms.ValidationError("Has repetido una competencia. Reúne sus tareas en un solo bloque.")
            seen.add(key)
            last = data["last_used"]
            if after_period(self.example.started, last) or after_period(last, self.example.ended):
                form.add_error("last_used", "El último uso debe estar dentro del periodo del ejemplo.")


Skills = forms.formset_factory(SkillForm, formset=SkillForms, min_num=1, validate_min=True,
                              extra=0, can_delete=True, max_num=20, validate_max=True)


def save_skills(item, skills):
    item.links.all().delete()
    for data in skills.cleaned_data:
        if not data or data.get("DELETE"):
            continue
        competency, _ = Competency.objects.get_or_create(
            normalized_name=competency_key(data["name"]), kind=data["kind"],
            defaults={"name": data["name"], "aliases": data["aliases"]},
        )
        group, _ = ProfileCompetency.objects.get_or_create(profile=item.profile, competency=competency)
        CompetencyEvidence.objects.create(profile_competency=group, evidence=item,
                                          **{key: data[key] for key in DETAILS})


@require_GET
def competencies(request):
    profile = CVProfile.objects.filter(pk=1).first()
    items = examples(profile)
    return render(request, "offers/competencies.html", {
        "items": sorted(items, key=lambda item: (item.active, -item.pk)),
        "summary": competency_summary(items),
    })


def edit_version(profile, items):
    _, baseline = profile_snapshot(profile)
    versions = [(item.pk, item.updated_at.isoformat()) for item in items]
    return sha256(f"{baseline}:{versions}".encode()).hexdigest()


@require_http_methods(["GET", "POST"])
@transaction.atomic
def edit_example(request, pk=None):
    profile = CVProfile.objects.filter(pk=1).first() or CVProfile()
    items = examples(profile)
    item = next((row for row in items if row.pk == pk), None)
    if pk is not None and not item:
        raise Http404
    version = edit_version(profile, items)
    answer = None
    answer_id = request.GET.get("interview")
    proposal = None
    proposal_id = request.GET.get("repository")
    if proposal_id is not None:
        if pk is not None or answer_id or not proposal_id.isdecimal() or len(proposal_id) > 18:
            raise Http404
        proposal = ProfileProposal.objects.select_for_update().select_related("source").filter(
            pk=proposal_id, source__in=repository_sources(request.user), section="repository",
        ).first()
        if not proposal:
            raise Http404
        if proposal.state != ProfileProposal.State.PENDING:
            return HttpResponse("Esta propuesta ya se ha revisado. Vuelve al análisis.", status=409)
        version = sha256(f"{version}:{proposal.pk}:{proposal.source.digest}:{proposal.decided_at}".encode()).hexdigest()
    if answer_id:
        if pk is not None or not answer_id.isdecimal():
            raise Http404
        answer = InterviewAnswer.objects.select_related("question").filter(
            pk=answer_id, question__owner=request.user, evidence=None,
        ).exclude(question__kind="").first()
        if not answer or answer.question.profile_id not in (None, profile.pk):
            raise Http404
        version = sha256(f"{version}:{answer.pk}:{answer.updated_at}".encode()).hexdigest()
    criteria = Criteria.objects.filter(pk=1).first()
    data = request.POST if request.method == "POST" else None
    if data is not None and data.get("version") != version:
        return HttpResponse("El perfil ha cambiado. Copia tus cambios y recarga el ejemplo.", status=409)
    initial = []
    if item:
        for link in item.details:
            competency = link.profile_competency.competency
            initial.append({"name": competency.name, "kind": competency.kind,
                            **{key: getattr(link, key) for key in DETAILS}})
    values = {} if item else {"origin": request.GET.get("origin", "personal")}
    if answer:
        values = {"action": answer.text, "origin": answer.question.origin or "personal"}
        initial.append({"name": answer.question.target, "kind": answer.question.kind})
    if proposal:
        if profile.pk:
            projects = [p for p in profile.projects.all() if canonical_url(p.url) == proposal.source.repository_url]
            if len(projects) == 1:
                values["origin"] = f"projects:{projects[0].pk}"
        initial.append({"name": proposal.fields["skill"], "kind": Competency.Kind.TECHNOLOGY})
    form = ExampleForm(data, instance=item or Evidence(profile=profile), profile=profile, initial=values,
                       from_repository=bool(proposal))
    skills = Skills(data, initial=initial, prefix="skills", example=form.instance)
    needs_review = item and not item.active
    if data is not None:
        operation = data.get("operation")
        if operation in ("delete", "pause") and item:
            if operation == "delete":
                item.delete()
                messages.success(request, "Ejemplo eliminado.")
            else:
                item.confirmed = False
                item.save()
                messages.success(request, "Ejemplo en pausa. Confírmalo de nuevo cuando quieras utilizarlo.")
        elif operation == "confirm":
            valid = form.is_valid()
            if skills.is_valid() and valid:
                if not profile.pk:
                    profile.pk = 1
                    profile.save()
                ProfileSource.objects.filter(creator=request.user, profile=None).update(profile=profile)
                example = form.save(commit=False)
                example.profile = profile
                example.confirmed = True
                example.save()
                save_skills(example, skills)
                if proposal:
                    proposal.evidence = example
                    proposal.state = ProfileProposal.State.ACCEPTED
                    proposal.decided_at = timezone.now()
                    proposal.save(update_fields=["evidence", "state", "decided_at"])
                if answer:
                    answer.evidence = example
                    answer.save(update_fields=["evidence"])
                    answer.question.profile = profile
                    answer.question.save()
                messages.success(request, "Ejemplo confirmado en tu perfil.")
            else:
                operation = None
        else:
            return HttpResponseBadRequest("Acción no válida.")
        if operation:
            profile.competencies.filter(links__isnull=True).delete()
            if criteria and criteria.auto_fit_limit:
                transaction.on_commit(lambda: refresh_recommendations(criteria))
            if proposal:
                return redirect("review_repository", pk=proposal.source_id)
            return redirect("interview" if answer else "competencies")
    names = {skill.strip() for skill in profile.skills.splitlines() if skill.strip()}
    names.update(link.profile_competency.competency.name for row in items for link in row.details)
    names.update(tech["name"] for tech in TECHNOLOGIES.values())
    origin = proposal
    if item:
        origin = ProfileProposal.objects.select_related("source").filter(
            source__in=repository_sources(request.user), evidence=item,
        ).first()
    return render(request, "offers/edit_example.html", {
        "repository_origin": origin,
        "form": form, "skills": skills, "item": item, "version": version, "interview_answer": answer,
        "names": sorted(names, key=str.casefold), "needs_review": needs_review,
        "auto_fit_limit": criteria.auto_fit_limit if criteria else 0,
    })
