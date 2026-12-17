"""Private CV imports and explicit, versioned decisions on profile suggestions."""

from hashlib import sha256

from django import forms
from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .cv_ai import CVGenerationError
from .cv_import import IDENTITY, ImportForm, extract_facts
from .models import CVProfile, ProfileDraft, ProfileProposal, ProfileSource
from .profile import COLLECTIONS, SECTIONS, CVProfileForm, draft_version, profile_snapshot

State = ProfileProposal.State
LISTS = {"skills", "languages"}


def normalized(value):
    return " ".join(value.split()).casefold()


def matches(key, fields, row):
    """Match the whole identity and distinguish separate periods at the same employer."""
    if not all(fields.get(name) and normalized(fields[name]) == normalized(row.get(name, ""))
               for name in IDENTITY[key]):
        return False
    return not (fields.get("period") and row.get("period")) or normalized(fields["period"]) == normalized(row["period"])


def additions(current, value):
    known = {normalized(item) for item in current.splitlines()}
    return normalized(value) not in known


def build_proposals(facts, saved, baseline):
    seen = set()
    proposals = []
    for key, fields, excerpt in facts:
        target = None
        current = saved[key]
        if key in COLLECTIONS:
            if not fields.get(IDENTITY[key][0]):
                continue
            candidates = [row for row in current if matches(key, fields, row)]
            current = candidates[0] if len(candidates) == 1 else {}
            target = current.get("id")
        if key in LISTS:
            if not additions(current[key], fields[key]):
                continue
        elif all(normalized(current.get(name, "")) == normalized(value) for name, value in fields.items()):
            continue
        identity = (key, tuple(sorted((name, normalized(value)) for name, value in fields.items())))
        if identity in seen:
            continue
        seen.add(identity)
        proposals.append(ProfileProposal(
            section=key, target_id=target, fields=fields, excerpt=excerpt[:3000], baseline=baseline,
        ))
        if len(proposals) > 200:
            raise forms.ValidationError("Hay más de 200 propuestas. Importa una parte del CV cada vez.")
    if not proposals:
        raise forms.ValidationError("No se encontraron datos nuevos. Comprueba los títulos de las secciones.")
    return proposals


@transaction.atomic
def store_import(user, digest, used_ai, facts):
    profile = CVProfile.objects.filter(pk=1).first()
    saved, baseline = profile_snapshot(profile or CVProfile())
    proposals = build_proposals(facts, saved, baseline)
    source, created = ProfileSource.objects.get_or_create(
        creator=user, kind="cv", digest=digest, defaults={"profile": profile, "used_ai": used_ai},
    )
    if created:
        for proposal in proposals:
            proposal.source = source
        ProfileProposal.objects.bulk_create(proposals)
    return source


@require_http_methods(["GET", "POST"])
def profile_import(request):
    sources = ProfileSource.objects.filter(creator=request.user, kind="cv")
    form = ImportForm(request.POST, request.FILES) if request.method == "POST" else ImportForm()
    if form.is_valid():
        text, use_ai = form.cleaned_data["text"], form.cleaned_data["use_ai"]
        digest = sha256(text.encode()).hexdigest()
        source = sources.filter(digest=digest).first()
        if source:
            messages.info(request, "Este CV ya se había importado. Hemos recuperado tu revisión anterior.")
            return redirect("review_import", pk=source.pk)
        try:
            # Finish extraction (including any remote call) outside the database transaction.
            facts = list(extract_facts(text, use_ai))
            source = store_import(request.user, digest, use_ai, facts)
        except (forms.ValidationError, CVGenerationError) as error:
            form.add_error(None, error if isinstance(error, forms.ValidationError) else str(error))
        else:
            return redirect("review_import", pk=source.pk)
    return render(request, "offers/profile_import.html", {
        "form": form, "sources": sources.annotate(
            pending=Count("proposals", filter=Q(proposals__state=State.PENDING)),
        ).order_by("-created_at"),
    })


def formset_data(key, rows):
    data = {f"{key}-TOTAL_FORMS": str(len(rows)), f"{key}-INITIAL_FORMS": str(len(rows))}
    for index, row in enumerate(rows):
        for name in ("id", *COLLECTIONS[key][0].form.base_fields):
            data[f"{key}-{index}-{name}"] = str(row[name])
    return data


def comparison(proposal, saved, changes):
    """Compare with the exact editable values, protecting even intentional blanks and removals."""
    key = proposal.section
    form = CVProfileForm
    current = saved[key]
    draft = changes.get(key, current)
    prefix = ""
    blocked = False
    title = SECTIONS[key][0]
    if key in COLLECTIONS:
        factory = COLLECTIONS[key][0]
        form = factory.form
        title += " · " + " · ".join(proposal.fields[name] for name in IDENTITY[key] if name in proposal.fields)
        draft = changes[key] if key in changes else formset_data(key, saved[key])
        total = int(draft[f"{key}-TOTAL_FORMS"])
        current = next((row for row in saved[key] if row["id"] == proposal.target_id), {})
        if proposal.target_id:
            blocked = not current or not matches(key, proposal.fields, current)
            if current:
                prefix = f"{key}-{saved[key].index(current)}-"
                blocked |= bool(draft.get(prefix + "DELETE"))
                # Never attach the original job's responsibilities to a renamed draft job.
                blocked |= any(
                    normalized(draft.get(prefix + name, current[name])) != normalized(current[name])
                    for name in (*IDENTITY[key], "period")
                )
        else:
            prefix = f"{key}-{total}-"
            blocked = total >= factory.max_num or any(matches(key, proposal.fields, row) for row in saved[key])
            for i in range(total):
                row = {name: draft.get(f"{key}-{i}-{name}", "") for name in (*IDENTITY[key], "period")}
                if matches(key, proposal.fields, row):
                    blocked = True
                    break
    fields, updates = [], {}
    for name, value in proposal.fields.items():
        confirmed = current.get(name, "")
        previous = draft.get(prefix + name, confirmed)
        edited = previous.replace("\r\n", "\n") != confirmed.replace("\r\n", "\n")
        if key in LISTS:
            if additions(previous, value):
                updates[name] = previous + ("\n" if previous and not previous.endswith("\n") else "") + value
        elif not edited and normalized(previous) != normalized(value):
            updates[name] = value
        fields.append({"label": form.base_fields[name].label, "previous": previous, "value": value,
                       "protected": edited and key not in LISTS})
    return {"proposal": proposal, "title": title, "fields": fields, "prefix": prefix,
            "updates": {} if blocked else updates, "additive": key in LISTS, "blocked": blocked}


def apply_updates(item, saved, changes):
    proposal, updates = item["proposal"], item["updates"]
    key = proposal.section
    if key in COLLECTIONS:
        if key not in changes:
            changes[key] = formset_data(key, saved[key])
        if not proposal.target_id:
            count = f"{key}-TOTAL_FORMS"
            changes[key][count] = str(int(changes[key][count]) + 1)
        changes[key].update({item["prefix"] + name: value for name, value in updates.items()})
    else:
        changes.setdefault(key, saved[key].copy()).update(updates)
    proposal.accepted_fields = proposal.fields if key in LISTS else updates


@require_http_methods(["GET", "POST"])
@transaction.atomic
def review_import(request, pk):
    source = get_object_or_404(ProfileSource, pk=pk, creator=request.user, kind="cv")
    if request.method == "POST" and request.POST.get("action") == "delete":
        source.delete()
        messages.info(request, "Importación eliminada. El borrador y el perfil siguen intactos.")
        return redirect("profile_import")

    profile = CVProfile.objects.filter(pk=1).first() or CVProfile()
    saved, baseline = profile_snapshot(profile)
    draft = ProfileDraft.objects.filter(owner=request.user).first()
    changes = draft.sections if draft else {}
    stale = draft and draft.baseline != baseline
    proposals = list(source.proposals.order_by("pk"))
    pending = {str(p.pk): p for p in proposals if p.state == State.PENDING}
    version = sha256((draft_version(baseline, draft) + ":" + ",".join(pending)).encode()).hexdigest()
    if request.method == "POST":
        action = request.POST.get("action")
        selected = set(request.POST.getlist("selected"))
        if stale or request.POST.get("version") != version:
            return HttpResponse("El perfil o la revisión ha cambiado. Recarga antes de continuar.", status=409)
        if action not in ("accept", "reject") or not selected.issubset(pending):
            return HttpResponseBadRequest("Selección no válida.")
        if not selected:
            messages.info(request, "Selecciona al menos una propuesta.")
            return redirect("review_import", pk=pk)
        accepted = []
        for pid, proposal in pending.items():
            if pid not in selected:
                continue
            item = comparison(proposal, saved, changes)
            if action == "reject":
                proposal.state = State.REJECTED
            elif item["updates"]:
                apply_updates(item, saved, changes)
                proposal.state = State.ACCEPTED
                accepted.append(proposal)
            else:
                proposal.state = State.SUPERSEDED
            proposal.decided_at = timezone.now()
        ProfileProposal.objects.bulk_update(
            [pending[pid] for pid in selected], ["state", "accepted_fields", "decided_at"],
        )
        if accepted:
            ProfileDraft.objects.update_or_create(
                owner=request.user, defaults={"sections": changes, "baseline": baseline},
            )
            messages.success(request, f"Propuestas añadidas al borrador: {len(accepted)}. Revisa antes de guardar.")
            return redirect("cv_profile")
        messages.info(request, "Revisión guardada. El borrador no ha cambiado.")
        return redirect("review_import", pk=pk)

    items = [] if stale else [comparison(proposal, saved, changes) for proposal in pending.values()]
    items.sort(key=lambda item: list(SECTIONS).index(item["proposal"].section))
    return render(request, "offers/review_import.html", {
        "source": source, "version": version, "stale": stale,
        "items": items,
        "decisions": [proposal for proposal in proposals if proposal.state != State.PENDING],
    })
