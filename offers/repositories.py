"""Private repository history and review decisions for the signed-in editor."""

from hashlib import sha256

from django import forms
from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .github_repository import MAX_FILES, RepositoryError, canonical_url, collect, resolve
from .models import CVProfile, ProfileProposal, ProfileSource
from .repository_signals import RULES, question_for, safe_path


State = ProfileProposal.State


class RepositoryForm(forms.Form):
    url = forms.CharField(label="Repositorio público de GitHub", max_length=250, widget=forms.TextInput(
        attrs={"placeholder": "https://github.com/usuario/proyecto", "list": "project-repositories"},
    ))
    scope = forms.CharField(label="Carpeta autorizada (opcional)", max_length=300, required=False,
                            widget=forms.TextInput(attrs={"placeholder": "Por ejemplo, backend/api"}))
    consent = forms.BooleanField(
        label="Autorizo la lectura del listado de archivos y del código dentro del ámbito indicado.",
        error_messages={"required": "Autoriza la lectura antes de analizar el repositorio."},
    )

    def clean_url(self):
        url = canonical_url(self.cleaned_data["url"])
        if not url:
            raise forms.ValidationError("Usa la URL https://github.com/usuario/proyecto, sin ramas ni parámetros.")
        return url

    def clean_scope(self):
        scope = self.cleaned_data["scope"].removesuffix("/")
        if self.cleaned_data["scope"] and not safe_path(scope):
            raise forms.ValidationError("Indica una carpeta relativa válida, sin rutas ocultas ni datos sensibles.")
        return scope


def sources(user):
    return ProfileSource.objects.filter(creator=user, kind="repository").filter(
        Q(profile_id=1) | Q(profile_id=None)
    )


@transaction.atomic
def store_analysis(user, snapshot, findings, reviewed, partial):
    source, created = ProfileSource.objects.get_or_create(
        creator=user, kind="repository", digest=snapshot.digest,
        defaults={
            "profile": CVProfile.objects.filter(pk=1).first(), "repository_url": snapshot.url,
            "revision": snapshot.revision, "scope": snapshot.scope, "files_reviewed": reviewed, "partial": partial,
        },
    )
    if created:
        ProfileProposal.objects.bulk_create([
            ProfileProposal(
                source=source, section="repository", baseline=snapshot.digest, excerpt=RULES[key][1],
                fields={"rule": key, "skill": RULES[key][0], "question": question_for(key), "references": references},
            ) for key, references in findings.items()
        ])
    return source


@require_http_methods(["GET", "POST"])
def repositories(request):
    history = sources(request.user)
    form = RepositoryForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        try:
            snapshot = resolve(form.cleaned_data["url"], form.cleaned_data["scope"])
            source = history.filter(digest=snapshot.digest).first()
            if source:
                messages.info(request, "Ya habías analizado esta revisión y carpeta. Conservamos tus decisiones.")
            else:
                source = store_analysis(request.user, snapshot, *collect(snapshot))
            return redirect("review_repository", pk=source.pk)
        except RepositoryError as error:
            form.add_error(None, str(error))
    profile = CVProfile.objects.filter(pk=1).first()
    projects = []
    if profile:
        for project in profile.projects.all():
            if url := canonical_url(project.url):
                projects.append((project.name, url))
    return render(request, "offers/repositories.html", {
        "form": form, "projects": projects, "limit": MAX_FILES,
        "history": history.annotate(
            pending=Count("proposals", filter=Q(proposals__state=State.PENDING)),
        ).order_by("-created_at"),
    })


@require_http_methods(["GET", "POST"])
@transaction.atomic
def review_repository(request, pk):
    source = get_object_or_404(sources(request.user).select_for_update(), pk=pk)
    items = list(source.proposals.select_related("evidence").order_by("pk"))
    states = [(item.pk, item.state, item.decided_at, item.evidence_id) for item in items]
    version = sha256(repr((source.pk, source.digest, states)).encode()).hexdigest()
    if request.method == "POST":
        if request.POST.get("version") != version:
            return HttpResponse("El análisis ha cambiado. Recarga la página para continuar.", status=409)
        action = request.POST.get("action")
        if action == "delete":
            source.delete()
            messages.success(request, "Análisis eliminado. Los ejemplos confirmados se conservan en tu perfil.")
            return redirect("repositories")
        item = next((item for item in items if str(item.pk) == request.POST.get("proposal")), None)
        if not item:
            raise Http404
        if action == "reject" and item.state == State.PENDING:
            item.state = State.REJECTED
        elif action == "restore" and not item.evidence_id and item.state in (State.REJECTED, State.ACCEPTED):
            item.state = State.PENDING
        else:
            return HttpResponseBadRequest("Acción no válida.")
        item.decided_at = timezone.now()
        item.save(update_fields=["state", "decided_at"])
        return redirect("review_repository", pk=pk)
    return render(request, "offers/review_repository.html", {
        "repository": source, "items": items, "version": version,
    })
