"""Review offer answers locally before reusing them in the shared profile."""

import hashlib
from dataclasses import dataclass

from django import forms
from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_http_methods

from .clarification_facts import UNCERTAIN, Use, restricted_text
from .matching import normalize, posting_identity
from .models import (
    ApplicationPosting, CVProfile, ClarificationProposal, Criteria, LatestPostingFit,
    OfferFitReview, SearchSnapshot,
)
from .profile import refresh_recommendations


class ProposalForm(forms.ModelForm):
    class Meta:
        model = ClarificationProposal
        fields = ["topic", "statement", "use"]
        widgets = {
            "topic": forms.TextInput(attrs={"placeholder": "Por ejemplo, tablas dinámicas en Excel"}),
            "statement": forms.Textarea(attrs={"rows": 4}),
            "use": forms.RadioSelect,
        }

    def clean(self):
        data = super().clean()
        use = data.get("use")
        text = f"{data.get('topic', '')} {data.get('statement', '')}"
        if use in (Use.CV, Use.ASSESSMENT) and restricted_text(text):
            self.add_error("statement", "Describe solo lo que sí has hecho o selecciona otra opción de uso.")
        if use == Use.ABSENCE and UNCERTAIN.search(normalize(text)):
            self.add_error("use", "Si tienes dudas, guarda una propuesta sin confirmar esta ausencia.")
        return data


@dataclass
class Entry:
    posting: str
    review: OfferFitReview
    origin: str
    proposal: ClarificationProposal | None = None

    @property
    def answer(self):
        return self.review.review["clarification"]

    def version(self, user):
        item = self.proposal
        values = (user.pk, self.posting, self.review.pk, self.answer["question"], self.answer["answer"],
                  item.pk if item else None, item.updated_at if item else None)
        return hashlib.sha256(repr(values).encode()).hexdigest()


def entries(user, posting=None):
    """Keep the original source through re-evaluations and group saved posting aliases."""
    postings = ApplicationPosting.objects.select_related("application").only(
        "key", "application__title", "application__company",
    )
    if posting:
        postings = postings.filter(application__posting_keys__key=posting)
    links = postings.in_bulk()
    labels = {}
    snapshot = SearchSnapshot.objects.filter(pk=1).first()
    matches = snapshot.data.get("matches", []) if snapshot else []
    for match in matches:
        offer = match["offer"]
        labels[posting_identity(offer["url"])] = f"{offer['title']} · {offer['company']}"

    def group(key):
        return links[key].application_id if key in links else key

    grouped = {}
    proposals = ClarificationProposal.objects.filter(profile_id=1).filter(
        Q(creator=user) | Q(confirmed=True)
    ).select_related("review").order_by("-confirmed", "-updated_at")
    latest = LatestPostingFit.objects.filter(review__review__has_key="clarification").select_related("review")
    if posting:
        keys = {posting, *links}
        proposals = proposals.filter(posting_key__in=keys)
        latest = latest.filter(pk__in=keys)
    for item in proposals:
        grouped.setdefault(group(item.posting_key), Entry(item.posting_key, item.review, item.origin, item))
    for fit in latest.order_by("-updated_at"):
        key = fit.pk
        answer = fit.review.review.get("clarification")
        if not answer or not answer.get("question") or not answer.get("answer"):
            continue
        origin = labels.get(key, "Oferta anterior")
        if key in links:
            app = links[key].application
            origin = f"{app.title} · {app.company}"
        grouped.setdefault(group(key), Entry(key, fit.review, origin))
    return grouped.values()


@require_GET
def clarifications(request):
    return render(request, "offers/clarifications.html", {"entries": entries(request.user)})


@require_http_methods(["GET", "POST"])
@transaction.atomic
def edit_clarification(request, posting):
    entry = next(iter(entries(request.user, posting)), None)
    if not entry:
        raise Http404
    if posting != entry.posting:
        return redirect("edit_clarification", posting=entry.posting)
    proposal = entry.proposal
    version = entry.version(request.user)
    if not CVProfile.objects.filter(pk=1).exists():
        messages.info(request, "Guarda primero tu perfil para poder reutilizar aclaraciones.")
        return redirect("cv_profile")
    if request.method == "POST":
        if proposal and proposal.creator_id != request.user.pk:
            return HttpResponse(status=403)
        if request.POST.get("version") != version:
            return HttpResponse("La aclaración ha cambiado. Recarga la página antes de continuar.", status=409)
        action = request.POST.get("action")
        active = bool(proposal and proposal.confirmed)
        was_absence = active and proposal.use == Use.ABSENCE
        if action == "remove" and proposal:
            proposal.delete()
            if active:
                refresh_after_change()
            messages.success(request, "Se ha retirado del perfil. La respuesta original sigue en la oferta."
                             if active else "Propuesta descartada. Se conserva la respuesta original.")
            return redirect("clarifications")
        if action != "confirm" and (action != "draft" or active):
            return HttpResponseBadRequest("Acción no válida.")
        form = ProposalForm(request.POST, instance=proposal)
        if form.is_valid() and action == "confirm" and form.cleaned_data["use"] == Use.UNKNOWN:
            form.add_error("use", "Elige un uso para confirmar o guarda la propuesta para más tarde.")
        if form.is_valid():
            item = form.save(commit=False)
            if not proposal:
                item.profile_id = 1
                item.creator = request.user
                item.posting_key = posting
                item.review = entry.review
                item.origin = entry.origin
            item.confirmed = action == "confirm"
            changed = (not active or was_absence != (item.use == Use.ABSENCE)
                       or bool({"topic", "statement"}.intersection(form.changed_data)))
            item.save()
            if item.confirmed and changed:
                refresh_after_change()
            messages.success(request, "Aclaración confirmada en el perfil." if item.confirmed
                             else "Propuesta privada guardada. Aún no se utiliza en el perfil.")
            return redirect("clarifications")
    else:
        initial = {} if proposal else {"statement": entry.answer["answer"]}
        form = ProposalForm(instance=proposal, initial=initial)
    return render(request, "offers/edit_clarification.html", {
        "entry": entry, "form": form, "version": version,
    })


def refresh_after_change():
    criteria = Criteria.objects.filter(pk=1, auto_fit_limit__gt=0).first()
    if criteria:
        transaction.on_commit(lambda: refresh_recommendations(criteria))
