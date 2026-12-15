from concurrent.futures import ThreadPoolExecutor

from django.conf import settings
from django.core import signing
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST, require_http_methods

from .applications import (
    ConflictingApplications, application_links, change_application_status, mark_application_submitted,
    record_application, saved_match,
)
from .assistant import assistant_panel
from .connectors import ashby, greenhouse, jobicy, lever, remotive, tecnoempleo
from .connectors.common import BoardError
from .cv import get_or_create_cv_version
from .cv_ai import APPLICATION_VERDICTS, CVGenerationError, CVGenerationForm, CVTextForm, cv_text_content, generate_cv_text, text_sections
from .forms import ApplicationStatusForm, CriteriaForm, SentCVVersionForm
from .history import save_search
from .manual_import import ImportOfferForm
from .matching import find_matches, posting_identity
from .models import (
    Application, ApplicationPosting, ApplicationStatus, Criteria, CVProfile, CVVersion, JobBoard, LatestPostingFit,
    OfferFitReview, SearchSnapshot, TechnologyNote,
)
from .offer_fit import get_offer_fit
from .recommendations import profile_signals, shortlist


RESULT_FILTERS = {"todas", "nuevas", "anteriores", "recomendadas"}


def recommended_matches(results):
    keyed_results = [
        (result, {posting_identity(url) for _, url in application_links(result)})
        for result in results
    ]
    keys = {key for _, group in keyed_results for key in group}
    known = ApplicationPosting.objects.filter(pk__in=keys).values_list("key", "application_id", "application__status")
    applications, submitted = {}, set()
    for key, application_id, status in known:
        applications[key] = application_id
        if status != ApplicationStatus.INTERESTED:
            submitted.add(application_id)
    for result, group in keyed_results:
        result["posting_identity"] = posting_identity(result["offer"]["url"])
        result["application_ids"] = sorted({applications[key] for key in group if key in applications})
    signals = profile_signals(CVProfile.objects.filter(pk=1).first())
    return shortlist(results, signals, submitted), bool(signals)


def fetch_job_board(board):
    if board.source == JobBoard.Source.GREENHOUSE:
        return greenhouse.fetch_board(board.token, board.company, settings.GREENHOUSE_TIMEOUT)
    if board.source == JobBoard.Source.LEVER:
        return lever.fetch_board(board.token, board.company, board.region, settings.LEVER_TIMEOUT)
    if board.source == JobBoard.Source.ASHBY:
        return ashby.fetch_board(board.token, board.company, settings.ASHBY_TIMEOUT)
    portals = {
        JobBoard.Source.JOBICY: jobicy,
        JobBoard.Source.REMOTIVE: remotive,
        JobBoard.Source.TECNOEMPLEO: tecnoempleo,
    }
    if board.source in portals:
        return portals[board.source].fetch_board(settings.PORTAL_TIMEOUT)
    raise BoardError("Fuente desconocida.")


def search(request):
    criteria = Criteria.objects.filter(pk=1).first() or Criteria(pk=1)
    form = CriteriaForm(request.POST if request.method == "POST" else None, instance=criteria)
    boards = JobBoard.objects.filter(enabled=True)
    source_companies = {}
    for board in boards:
        source_companies.setdefault(board.source, []).append(board.company)
    context = {"form": form, "source_companies": source_companies}

    if request.user.is_staff and request.user.has_perm("offers.view_technologynote"):
        context["pending_technology_count"] = TechnologyNote.objects.filter(published=False).count()

    if request.method != "POST":
        snapshot = SearchSnapshot.objects.filter(pk=1).first()
        if snapshot and snapshot.data["criteria"] == [criteria.keywords, criteria.location, criteria.modality]:
            result_filter = request.GET.get("resultados", "todas")
            if result_filter not in RESULT_FILTERS:
                result_filter = "todas"
            results = snapshot.data["matches"]
            new_count = sum(result["is_new"] for result in results)
            recommended, has_signals = recommended_matches(results)
            visible = results
            if result_filter == "recomendadas":
                visible = recommended
            elif result_filter != "todas":
                visible = [result for result in results if result["is_new"] == (result_filter == "nuevas")]
            context.update(
                searched=True,
                matches=visible,
                result_filter=result_filter,
                total_count=len(results),
                recommended_count=len(recommended),
                has_signals=has_signals,
                new_count=new_count,
                previous_count=len(results) - new_count,
                failures=snapshot.data["failures"],
                consulted=snapshot.data["consulted"],
                source_stats=snapshot.data.get("source_stats", {}),
            )
        return render(request, "offers/search.html", context)
    if not form.is_valid():
        return render(request, "offers/search.html", context)

    criteria = form.save()
    if request.POST.get("action") == "save":
        return redirect("search")

    offers, failures = [], []
    stats = {
        source: {"boards": len(companies), "succeeded": 0, "offers": 0, "matches": 0}
        for source, companies in source_companies.items()
    }
    with ThreadPoolExecutor(max_workers=5) as executor:
        requests = [(board, executor.submit(fetch_job_board, board)) for board in boards]
        for board, result in requests:
            try:
                postings = result.result()
            except BoardError as error:
                failures.append((board.source, board.company, str(error)))
                continue
            offers.extend(postings)
            stats[board.source]["succeeded"] += 1
            stats[board.source]["offers"] += len(postings)

    matches = find_matches(offers, criteria)
    for match in matches:
        for source in match.sources:
            stats[source]["matches"] += 1
    save_search(criteria, matches, failures, len(boards) - len(failures), stats)
    return redirect("search")


@require_POST
def mark_application(request, posting):
    return save_search_application(posting, interested=False)


@require_POST
def save_interested_offer(request, posting):
    return save_search_application(posting, interested=True)


def search_match(posting):
    snapshot = get_object_or_404(SearchSnapshot, pk=1)
    for match in snapshot.data["matches"]:
        if posting_identity(match["offer"]["url"]) == posting:
            return match
    raise Http404("La oferta ya no está en los resultados de la última búsqueda.")


@require_http_methods(["GET", "POST"])
def import_offer(request):
    form = ImportOfferForm(request.POST if request.method == "POST" else None)
    context = {}
    if form.is_valid():
        existing = ApplicationPosting.objects.filter(pk=posting_identity(form.cleaned_data["url"])).first()
        if existing:
            context["existing_id"] = existing.application_id
        elif request.POST.get("action") == "detect":
            try:
                form = ImportOfferForm(initial=form.suggested_fields())
                context["suggested"] = True
            except CVGenerationError as error:
                form.add_error(None, str(error))
        else:
            application = record_application(form.as_match(), interested=True)
            return redirect("application_detail", pk=application.pk)
    return render(request, "offers/import_offer.html", {**context, "form": form})


@require_http_methods(["GET", "POST"])
def search_offer_fit(request, posting):
    match = search_match(posting)
    result_filter = request.GET.get("resultados", "")
    query = {"resultados": result_filter} if result_filter in RESULT_FILTERS - {"todas"} else None
    return offer_fit_response(request, match, reverse("search_offer_fit", args=[posting], query=query),
                              reverse("search", query=query))


@require_http_methods(["GET", "POST"])
def application_offer_fit(request, pk):
    application = get_object_or_404(Application, pk=pk, status=ApplicationStatus.INTERESTED)
    match = saved_match(application)
    if not match:
        raise Http404("No hay una oferta guardada para esta candidatura.")
    return offer_fit_response(request, match, reverse("application_offer_fit", args=[pk]),
                              reverse("pending_applications"), pending=True)


def assistant_response(request, panel, page_url):
    if not panel:
        return HttpResponse("Vuelve a abrir el encaje de esta oferta antes de preguntar.", status=409)
    if request.headers.get("X-JobPilot-Panel") == "assistant":
        return render(request, "offers/assistant.html", {"assistant": panel})
    if panel["sent"]:
        return redirect(page_url + "#asistente")
    # A regular form submission with errors renders the whole page.
    return None


def offer_fit_response(request, match, fit_url, back_url, *, pending=False):
    profile = CVProfile.objects.filter(pk=1).first()
    asking = request.POST.get("action") == "ask_assistant"
    error = ""
    review = None
    try:
        if asking:
            review = get_offer_fit(profile, match)
        elif request.method == "POST" and "answer" in request.POST:
            review = get_offer_fit(profile, match)
            review = get_offer_fit(profile, match, answer=request.POST["answer"],
                                   question_id=request.POST.get("question_id"))
        else:
            review = get_offer_fit(profile, match, generate=request.method == "POST")
    except CVGenerationError as exc:
        error = str(exc)
    if review and not error and request.method == "POST" and not asking:
        return redirect(fit_url)

    assistant = assistant_panel(request, match, review)
    if asking:
        response = assistant_response(request, assistant, fit_url)
        if response is not None:
            return response
    keys = {posting_identity(url) for _, url in application_links(match)}
    return render(request, "offers/search_offer_fit.html", {
        "match": match,
        "posting": posting_identity(match["offer"]["url"]),
        "review": review,
        "assistant": assistant,
        "verdict": APPLICATION_VERDICTS[review["verdict"]] if review else "",
        "error": error,
        "back_url": back_url,
        "pending": pending,
        "application_ids": sorted(set(
            ApplicationPosting.objects.filter(pk__in=keys).values_list("application_id", flat=True),
        )),
    })


def save_search_application(posting, *, interested):
    match = search_match(posting)
    profile = CVProfile.objects.filter(pk=1).first()
    try:
        fit_review = get_offer_fit(profile, match)
    except CVGenerationError:
        fit_review = None
    try:
        application = record_application(match, interested=interested, fit_review=fit_review)
    except ConflictingApplications:
        return HttpResponse("Esta vacante coincide con varias candidaturas guardadas.", status=409)
    if interested and application.status == ApplicationStatus.INTERESTED:
        return redirect("pending_applications")
    return redirect("application_detail", pk=application.pk)


def application_list(request):
    status = request.GET.get("estado", "")
    statuses = ApplicationStatus.submitted_choices()
    applications = Application.objects.exclude(status=ApplicationStatus.INTERESTED).order_by("-applied_at", "-pk")
    if status in dict(statuses):
        applications = applications.filter(status=status)
    else:
        status = ""
    return render(request, "offers/application_list.html", {
        "applications": applications,
        "selected_status": status,
        "statuses": statuses,
    })


def attach_latest_reviews(applications):
    keys_by_application = {
        app.pk: [posting_identity(url) for _, url in app.original_links] for app in applications
    }
    keys = {key for group in keys_by_application.values() for key in group}
    latest = LatestPostingFit.objects.select_related("review").in_bulk(keys)
    saved_questions = OfferFitReview.objects.in_bulk({
        app.fit_review["question_id"] for app in applications if app.fit_review.get("question_id")
    })
    for app in applications:
        linked = [latest[key] for key in keys_by_application[app.pk] if key in latest]
        review = app.fit_review
        if linked:
            review = max(linked, key=lambda fit: fit.updated_at).review.review
        elif review.get("question_id") in saved_questions:
            review = saved_questions[review["question_id"]].review
        app.latest_review = review
        app.fit_verdict = APPLICATION_VERDICTS.get(review.get("verdict"), "Sin valorar")
        app.pending_question = review.get("question") if not review.get("clarification") else ""


def pending_applications(request):
    applications = list(Application.objects.filter(status=ApplicationStatus.INTERESTED).order_by("-pk"))
    attach_latest_reviews(applications)
    return render(request, "offers/application_list.html", {
        "applications": applications,
        "pending": True,
    })


def attach_application_fit(request, application):
    attach_latest_reviews([application])
    application.saved_verdict = APPLICATION_VERDICTS.get(application.fit_review.get("verdict"), "")
    application.assistant = assistant_panel(request, saved_match(application), application.latest_review)


def application_detail(request, pk):
    application = get_object_or_404(Application, pk=pk)
    attach_application_fit(request, application)
    post_data = request.POST if request.method == "POST" else None
    action = post_data.get("action") if post_data is not None else None
    if action == "ask_assistant":
        response = assistant_response(request, application.assistant, reverse("application_detail", args=[pk]))
        if response is not None:
            return response
        post_data = None
    if application.status == ApplicationStatus.INTERESTED:
        return pending_application_detail(request, application, post_data, action)

    if action == "mark_applied":
        return redirect("application_detail", pk=pk)

    updating_cv = action == "save_cv_version"
    form = ApplicationStatusForm(
        None if updating_cv else post_data,
        initial={"status": application.status},
    )
    cv_form = SentCVVersionForm(post_data if updating_cv else None, application=application)
    if updating_cv and cv_form.is_valid():
        application.sent_cv_version = cv_form.cleaned_data["sent_cv_version"]
        application.save(update_fields=["sent_cv_version"])
        return redirect("application_detail", pk=application.pk)

    if form.is_valid():
        change_application_status(application.pk, form.cleaned_data["status"])
        if request.POST.get("return_to") == "application_list":
            status_filter = request.POST.get("estado", "")
            query = {"estado": status_filter} if status_filter in dict(ApplicationStatus.submitted_choices()) else None
            return redirect(reverse("application_list", query=query))
        return redirect("application_detail", pk=application.pk)

    return render(request, "offers/application_detail.html", {
        "application": application,
        "status_form": form,
        "cv_form": cv_form,
        "has_cv_versions": cv_form.fields["sent_cv_version"].queryset.exists(),
    })


def pending_application_detail(request, application, post_data, action):
    if action == "mark_applied":
        mark_application_submitted(application.pk)
        return redirect("application_detail", pk=application.pk)

    profile = CVProfile.objects.filter(pk=1).first()
    context = {"application": application, "pending": True}
    if profile is not None:
        prepared = (
            CVVersion.objects.values_list("content", flat=True).get(pk=application.prepared_cv_version_id)
            if application.prepared_cv_version_id else None
        )
        ai_content = prepared if prepared and "text_sections" in prepared else None
        generating = action in {"generate_ai_cv", "clarify_ai_cv"}
        generation = CVGenerationForm(
            post_data if generating else None,
            initial={
                "language": (
                    post_data.get("cv_language") if action in {"preview_ai_cv", "save_ai_cv"}
                    else ai_content["language"] if ai_content else "es"
                ),
                "answer": post_data.get("answer", "") if post_data is not None else "",
            },
        )
        context["generation_form"] = generation
        review_token = post_data.get("review_token", "") if post_data is not None else ""
        review_salt = f"cv-adaptation:{application.pk}"
        review = None
        if review_token:
            try:
                review = signing.loads(review_token, salt=review_salt)
            except signing.BadSignature:
                review_token = ""
        editor = None
        if action in {"preview_ai_cv", "save_ai_cv"}:
            editor = CVTextForm(post_data)
            if editor.is_valid():
                content = editor.content(profile)
                if action == "save_ai_cv":
                    return save_prepared_cv(application, content)
                context.update(content, cv_sections=text_sections(content), show_preview=True)
        elif ai_content:
            editor = CVTextForm(initial=ai_content["text_sections"] | {
                "headline": ai_content["profile"]["headline"], "cv_language": ai_content["language"],
            })
        if generating:
            if post_data.get("cv_language"):
                editor = CVTextForm(post_data)
            if generation.is_valid():
                clarification = None
                if action == "clarify_ai_cv":
                    answer = generation.cleaned_data["answer"]
                    if not review or not review.get("question_id"):
                        generation.add_error(None, "Vuelve a adaptar el CV para recuperar la pregunta.")
                    elif not answer:
                        generation.add_error("answer", "Responde a la pregunta del borrador para actualizarlo.")
                    else:
                        clarification = {"question_id": review["question_id"], "answer": answer}
                if not generation.errors:
                    try:
                        generated, review = generate_cv_text(
                            profile, application, generation.cleaned_data["language"], clarification=clarification,
                        )
                    except CVGenerationError as error:
                        generation.add_error(None, str(error))
                    else:
                        review_token = signing.dumps(review, salt=review_salt, compress=True)
                        editor = CVTextForm(initial=generated)
                        content = cv_text_content(profile, generated)
                        context.update(content, cv_sections=text_sections(content), show_preview=True)
                    # The shared assessment can succeed even when drafting or fact-checking fails.
                    attach_application_fit(request, application)
        if review and review.get("question_id") != application.latest_review.get("question_id"):
            review = review | {"question": "", "question_id": ""}
        context.update(text_form=editor, adaptation_review=review, review_token=review_token)
    return render(request, "offers/application_detail.html", context)


def save_prepared_cv(application, content):
    with transaction.atomic():
        version = get_or_create_cv_version(
            application.offer_snapshot["posting_key"], application.title, application.company, content,
        )
        updated = Application.objects.filter(pk=application.pk, status=ApplicationStatus.INTERESTED).update(
            prepared_cv_version=version,
        )
        if not updated:
            transaction.set_rollback(True)
    return redirect(reverse("application_detail", args=[application.pk]) + "#cv")
