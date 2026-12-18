"""Private, resumable profile diagnosis and guided interview."""

from collections import Counter
from datetime import timedelta
from hashlib import sha256

from django import forms
from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .cv_import import IDENTITY
from .interview_topics import diagnosis_topics
from .models import CVProfile, InterviewAnswer, ProfileDraft, ProfileProposal, ProfileQuestion, ProfileSource
from .profile import SECTIONS, draft_version, profile_snapshot, section_summary
from .profile_import import apply_updates, comparison

State = ProfileQuestion.State


class AnswerForm(forms.Form):
    text = forms.CharField(label="Tu respuesta", max_length=800, widget=forms.Textarea(attrs={
        "rows": 4, "placeholder": "Escribe con tus palabras. Puedes volver y corregirlo.",
    }))


def synchronize(owner, profile, topics):
    """Refresh the queue without changing past answers or the shared candidate."""
    rows = {q.fact: q for q in ProfileQuestion.objects.filter(owner=owner).select_related("answer")}
    for fact, topic in topics.items():
        row = rows.get(fact)
        values = {
            "profile_id": profile.pk, "section": topic.section, "target": topic.target,
            "origin": topic.origin, "kind": topic.kind, "trigger": topic.trigger,
            "posting_keys": sorted(topic.postings), "priority": topic.priority, "question": topic.question,
        }
        if not row:
            rows[fact] = ProfileQuestion.objects.create(owner=owner, fact=fact, **values)
        elif row.state != State.ANSWERED:
            if row.state == State.OBSOLETE:
                values.update(state=State.OPEN)
            if any(getattr(row, key) != value for key, value in values.items()):
                for key, value in values.items():
                    setattr(row, key, value)
                row.save()
    for fact, row in rows.items():
        if row.profile_id is None and profile.pk:
            row.profile = profile
            row.save(update_fields=["profile"])
        if fact not in topics and row.state == State.OPEN:
            row.state = State.OBSOLETE
            row.save()
        row.offers = list(topics[fact].postings.values()) if fact in topics else []
    return sorted(rows.values(), key=lambda row: (-row.priority, row.fact))


def section_status(saved, questions, items, draft):
    counts = Counter(q.section for q in questions)
    backed = Counter()
    for item in items:
        if item.active:
            backed["skills"] += 1
            if item.project_id:
                backed["projects"] += 1
            elif item.experience_id:
                backed["experience"] += 1
            elif item.education_id:
                backed["education"] += 1
    return [
        {"title": title, "key": key, "summary": section_summary(key, saved[key]),
         "open": counts[key], "examples": backed[key], "draft": draft and key in draft.sections}
        for key, (title, _) in SECTIONS.items()
    ]


def add_to_draft(answer, saved, baseline, draft):
    """Apply a field answer only to the vacant slot shown in this interview."""
    question = answer.question
    section = question.section
    if draft and draft.baseline != baseline:
        raise forms.ValidationError("El perfil ha cambiado. Resuelve primero el borrador anterior en Mi perfil.")
    changes = draft.sections if draft else {}
    target = int(question.origin.split(":")[1]) if question.origin else None
    proposal = ProfileProposal(section=section, target_id=target, fields={question.target: answer.text},
                               excerpt=answer.text, baseline=baseline)
    if target:
        row = next(row for row in saved[section] if row["id"] == target)
        proposal.fields.update({name: row[name] for name in IDENTITY[section]})
    item = comparison(proposal, saved, changes)
    if set(item["updates"]) != {question.target} or (section in ("skills", "languages")
                                                      and changes.get(section, {}).get(question.target)):
        raise forms.ValidationError("Ya tienes datos en este campo. Se conserva tu edición. Revísala en Mi perfil.")
    apply_updates(item, saved, changes)
    source = ProfileSource.objects.create(
        creator=question.owner, profile=question.profile, kind="interview",
        digest=sha256(f"{question.pk}:{answer.updated_at.isoformat()}".encode()).hexdigest(),
    )
    proposal.source = source
    proposal.state = ProfileProposal.State.ACCEPTED
    proposal.decided_at = timezone.now()
    proposal.save()
    answer.proposal = proposal
    answer.save()
    ProfileDraft.objects.update_or_create(owner=question.owner, defaults={"sections": changes, "baseline": baseline})


def handle_decision(request, row, form, saved, baseline, draft):
    action = request.POST.get("operation")
    if action == "resume":
        row.state, row.snooze_until = State.OPEN, None
        row.save()
        return redirect(reverse("interview", query={"question": row.pk}))
    if action in ("skip", "later"):
        row.state = State.SKIPPED if action == "skip" else State.OPEN
        row.snooze_until = timezone.now() + timedelta(days=7) if action == "later" else None
        row.save()
        messages.info(request, "Pregunta omitida." if action == "skip" else "Pregunta aplazada una semana.")
        return redirect("interview")
    if action not in ("answer", "prepare"):
        return HttpResponseBadRequest("Acción de entrevista no válida.")
    if not form.is_valid():
        return None
    text = form.cleaned_data["text"]
    if action == "prepare" and row.target == "headline" and (len(text) > 150 or len(text.splitlines()) > 1):
        form.add_error("text", "Escribe el título en una sola línea de hasta 150 caracteres.")
        return None
    answer, _ = InterviewAnswer.objects.update_or_create(question=row, defaults={"text": text})
    row.state = State.ANSWERED
    row.snooze_until = None
    row.save()
    if action == "prepare":
        if row.kind:
            return redirect(reverse("new_example", query={"interview": answer.pk}))
        try:
            add_to_draft(answer, saved, baseline, draft)
        except forms.ValidationError as error:
            messages.info(request, "Respuesta privada guardada. " + error.messages[0])
        else:
            messages.success(request, "Respuesta añadida al borrador. Confírmala en Mi perfil cuando quieras.")
    else:
        messages.success(request, "Respuesta privada guardada. Puedes revisarla en Respuestas.")
    return redirect("interview")


def question_version(row, version):
    answer_stamp = row.answer.updated_at if row.state == State.ANSWERED else None
    return sha256(f"{version}:{row.pk}:{row.updated_at}:{row.state}:{answer_stamp}".encode()).hexdigest()


@require_http_methods(["GET", "POST"])
@transaction.atomic
def interview(request):
    profile = CVProfile.objects.filter(pk=1).first() or CVProfile()
    saved, baseline = profile_snapshot(profile)
    draft = ProfileDraft.objects.filter(owner=request.user).first()
    topics, items = diagnosis_topics(profile, saved)
    rows = synchronize(request.user, profile, topics)
    now = timezone.now()
    answered = sorted((row for row in rows if row.state == State.ANSWERED),
                      key=lambda q: q.answer.updated_at, reverse=True)
    waiting = [row for row in rows if row.fact in topics and (
        row.state == State.SKIPPED or (row.snooze_until and row.snooze_until > now)
    )]
    pending = [row for row in rows if row.state == State.OPEN and row not in waiting]
    selected = request.POST.get("question") if request.method == "POST" else request.GET.get("question")
    current = next((q for q in rows if str(q.pk) == selected), None) if selected else next(iter(pending), None)
    if selected and not current:
        raise Http404
    profile_version = draft_version(baseline, draft)
    version = question_version(current, profile_version) if current else ""
    editing = current and current.state == State.ANSWERED
    form = AnswerForm(request.POST if request.method == "POST" else None,
                      initial={"text": current.answer.text} if editing else {})
    can_prepare = bool(current and current.fact in topics and not (
        editing and (current.answer.proposal_id or current.answer.evidence_id
                     or current.origin != topics[current.fact].origin
                     or current.question != topics[current.fact].question)
    ))
    if request.method == "POST":
        if (not selected or not current or (current.fact not in topics and not editing)
                or request.POST.get("version") != version):
            return HttpResponse("La entrevista ha cambiado. Copia tu respuesta y recarga la página.", status=409)
        action = request.POST.get("operation")
        if ((action == "resume") != (current in waiting) or (editing and action in ("skip", "later"))
                or (action == "prepare" and not can_prepare)):
            return HttpResponseBadRequest("La pregunta ya no admite esa acción.")
        response = handle_decision(request, current, form, saved, baseline, draft)
        if response:
            return response
    if current in waiting or (current and current.state == State.OBSOLETE):
        return redirect("interview")
    for question in waiting:
        question.version = question_version(question, profile_version)
    return render(request, "offers/interview.html", {
        "current": current, "form": form, "version": version, "editing": editing,
        "can_prepare": can_prepare,
        "pending": pending, "waiting": waiting, "answered": answered,
        "diagnosis": section_status(saved, pending, items, draft),
        "review_count": sum(not item.active for item in items),
    })
