from concurrent.futures import ThreadPoolExecutor

from django.conf import settings
from django.contrib import messages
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
from .automatic_fit import fit_progress, schedule_fits
from .connectors import ashby, greenhouse, jobicy, lever, remotive, tecnoempleo
from .connectors.common import BoardError
from .cv import get_or_create_cv_version
from .cv_ai import (
    APPLICATION_VERDICTS, SECTION_TITLES, CVGenerationError, CVGenerationForm, CVTextForm, cv_text_content,
    generate_cv_text, text_sections,
)
from .cv_pdf import render_cv_pdf
from .cv_strategy import CVOptionsForm, DEFAULTS, section_order
from .forms import ApplicationStatusForm, CriteriaForm, SentCVVersionForm
from .history import save_search
from .manual_import import ImportOfferForm
from .matching import find_matches, posting_identity
from .models import (
    Application, ApplicationPosting, ApplicationStatus, Criteria, CVProfile, CVVersion, InterviewAnswer, JobBoard, LatestPostingFit,
    OfferFitReview, ProfilePreference, SearchSnapshot, TechnologyNote,
)
from .offer_fit import get_offer_fit
from .personal_fit import personal_fit
from .preference_pay import annual_minimum
from .profile import SECTIONS, profile_snapshot, section_summary
from .recommendations import recommended_matches


RESULT_FILTERS = {"todas", "nuevas", "anteriores", "recomendadas"}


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


def current_snapshot(criteria):
    snapshot = SearchSnapshot.objects.filter(pk=1).first()
    if snapshot and snapshot.data.get("criteria") == [criteria.keywords, criteria.location, criteria.modality]:
        return snapshot


INTERVIEWS = (ApplicationStatus.INTERVIEW, ApplicationStatus.TECHNICAL_INTERVIEW, ApplicationStatus.TECHNICAL_ASSESSMENT)


def home(request):
    # Old bookmarks and forms used the root URL for search.
    if request.method == "POST" or "resultados" in request.GET:
        return search(request)
    profile = CVProfile.objects.filter(pk=1).first()
    filled = 0
    if profile:
        sections, _ = profile_snapshot(profile)
        filled = sum(bool(section_summary(key, sections[key])) for key in SECTIONS)
    criteria = Criteria.objects.filter(pk=1).first() or Criteria(pk=1)
    snapshot = current_snapshot(criteria)
    recommendations, signals = recommended_matches(snapshot.data["matches"]) if snapshot else ([], False)
    fit_progress(recommendations)
    saved = list(Application.objects.filter(status=ApplicationStatus.INTERESTED).order_by("-pk"))
    attach_latest_reviews(saved)
    sent = Application.objects.exclude(status=ApplicationStatus.INTERESTED)
    interviews = sent.filter(status__in=INTERVIEWS).order_by("-applied_at")
    return render(request, "offers/home.html", {
        "first_name": profile.full_name.split()[0] if profile and profile.full_name.strip() else "",
        "filled": filled, "section_count": len(SECTIONS),
        "searched": bool(snapshot), "has_signals": signals,
        "recommendations": recommendations[:4], "recommended_count": len(recommendations),
        "saved_count": len(saved), "sent_count": sent.count(),
        "question": next((app for app in saved if app.pending_question), None),
        "ready_count": sum(bool(app.prepared_cv_version_id) for app in saved),
        "interview_count": interviews.count(), "next_interview": interviews.first(),
    })


def search(request):
    criteria = Criteria.objects.filter(pk=1).first() or Criteria(pk=1)
    form = CriteriaForm(request.POST if request.method == "POST" else None, instance=criteria)
    boards = JobBoard.objects.filter(enabled=True)
    source_companies = {}
    for board in boards:
        source_companies.setdefault(board.source, []).append(board.company)
    context = {"form": form, "source_companies": source_companies, "has_api_key": bool(settings.OPENAI_API_KEY)}

    if request.user.is_staff and request.user.has_perm("offers.view_technologynote"):
        context["pending_technology_count"] = TechnologyNote.objects.filter(published=False).count()

    if request.method != "POST":
        snapshot = current_snapshot(criteria)
        if snapshot:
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
            for match in visible:
                match["annual_minimum"] = annual_minimum(match["offer"].get("description") or "")
            context.update(
                searched=True,
                progress=fit_progress(recommended),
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
    snapshot = save_search(criteria, matches, failures, len(boards) - len(failures), stats)
    if criteria.auto_fit_limit:
        recommended, _ = recommended_matches(snapshot.data["matches"])
        schedule_fits(recommended, criteria.auto_fit_limit)
    return redirect("search")


@require_POST
def mark_application(request, posting):
    return save_search_application(posting, interested=False)


@require_POST
def save_interested_offer(request, posting):
    return save_search_application(posting, interested=True, open_cv=request.POST.get("next") == "cv")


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
        return HttpResponse("No se ha podido recuperar el anuncio para esta conversación.", status=409)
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
        elif request.POST.get("action") == "retry_research":
            review = get_offer_fit(profile, match)
            review = get_offer_fit(profile, match, retry_research=True)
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
    links = application_links(match)
    keys = {posting_identity(url) for _, url in links}
    return render(request, "offers/search_offer_fit.html", {
        "match": match,
        "links": links,
        "personal": personal_fit(match, list(profile.preferences.all()) if profile else []),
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


def save_search_application(posting, *, interested, open_cv=False):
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
        if open_cv:
            return redirect(reverse("application_detail", args=[application.pk]) + "#cv")
        return redirect("pending_applications")
    return redirect("application_detail", pk=application.pk)


def application_list(request):
    status = request.GET.get("estado", "")
    statuses = ApplicationStatus.submitted_choices()
    applications = Application.objects.exclude(status=ApplicationStatus.INTERESTED).order_by("-applied_at", "-pk")
    if status == "interviews":
        applications = applications.filter(status__in=INTERVIEWS)
    elif status in dict(statuses):
        applications = applications.filter(status=status)
    else:
        status = ""
    groups = [
        ("Enviadas", [ApplicationStatus.APPLIED]),
        ("En proceso", INTERVIEWS),
        ("Con respuesta", [ApplicationStatus.OFFER_RECEIVED, ApplicationStatus.REJECTED]),
    ]
    board = request.GET.get("vista") != "lista"
    columns = []
    if board:
        for label, stages in groups:
            columns.append((label, [app for app in applications if app.status in stages]))
    return render(request, "offers/application_list.html", {
        "board": board, "columns": columns,
        "applications": applications,
        "selected_status": status,
        "statuses": statuses,
    })


def attach_latest_reviews(applications):
    preferences = list(ProfilePreference.objects.filter(profile_id=1))
    keys_by_application = {
        app.pk: [posting_identity(url) for _, url in app.original_links] for app in applications
    }
    keys = {key for group in keys_by_application.values() for key in group}
    latest = LatestPostingFit.objects.select_related("review").in_bulk(keys)
    saved_questions = OfferFitReview.objects.in_bulk({
        app.fit_review["question_id"] for app in applications if app.fit_review.get("question_id")
    })
    for app in applications:
        app.personal_fit = personal_fit(saved_match(app), preferences)
        linked = [latest[key] for key in keys_by_application[app.pk] if key in latest]
        review = app.fit_review
        if linked:
            latest_fit = max(linked, key=lambda fit: fit.updated_at)
            review = latest_fit.review.review
            app.clarification_posting = latest_fit.posting_key
        elif review.get("question_id") in saved_questions:
            review = saved_questions[review["question_id"]].review
        app.latest_review = review
        app.fit_verdict = APPLICATION_VERDICTS.get(review.get("verdict"), "Sin valorar")
        app.pending_question = review.get("question") if not review.get("clarification") else ""


def pending_applications(request):
    applications = list(Application.objects.filter(status=ApplicationStatus.INTERESTED).order_by("-pk"))
    attach_latest_reviews(applications)
    for app in applications:
        app.annual_minimum = annual_minimum(app.offer_snapshot.get("description") or "")
    selected = request.GET.get("filtro", "")
    if selected == "cv":
        applications = [app for app in applications if app.prepared_cv_version_id]
    elif selected == "preguntas":
        applications = [app for app in applications if app.pending_question]
    elif selected == "sin-valorar":
        applications = [app for app in applications if not app.latest_review]
    else:
        selected = ""
    return render(request, "offers/application_list.html", {
        "applications": applications,
        "pending": True, "selected": selected,
    })


def attach_application_fit(request, application):
    attach_latest_reviews([application])
    application.saved_verdict = APPLICATION_VERDICTS.get(application.fit_review.get("verdict"), "")
    application.assistant = assistant_panel(request, saved_match(application), application.latest_review)


def application_detail(request, pk):
    application = get_object_or_404(Application, pk=pk)
    if request.method == "POST" and request.POST.get("action") == "render_ai_cv":
        if application.status != ApplicationStatus.INTERESTED:
            raise Http404
        editor, options = CVTextForm(request.POST), CVOptionsForm(request.POST)
        if not editor.is_valid() or not options.is_valid() or not visible_cv(editor, options.cleaned_data):
            return HttpResponse(status=422)
        content = editor.content(get_object_or_404(CVProfile, pk=1), options.cleaned_data)
        return HttpResponse(render_cv_pdf(content), content_type="application/pdf",
                            headers={"Cache-Control": "private, no-store"})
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
            query = {}
            if status_filter in dict(ApplicationStatus.submitted_choices()) or status_filter == "interviews":
                query["estado"] = status_filter
            if request.POST.get("vista") == "lista":
                query["vista"] = "lista"
            return redirect(reverse("application_list", query=query))
        return redirect("application_detail", pk=application.pk)

    return render(request, "offers/application_detail.html", {
        "application": application,
        "status_form": form,
        "cv_form": cv_form,
        "has_cv_versions": cv_form.fields["sent_cv_version"].queryset.exists(),
    })


def visible_cv(editor, layout):
    return any(editor.cleaned_data[key] for key in section_order(layout))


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
        generating = action in {"generate_ai_cv", "clarify_ai_cv", "enrich_ai_cv"}
        initial = DEFAULTS | (ai_content or {}).get("layout", {})
        options = CVOptionsForm(post_data if generating or action in {"preview_ai_cv", "save_ai_cv"} else None,
                                initial=initial)
        layout = options.cleaned_data if options.is_valid() else initial
        context["cv_options"] = options
        context["pending_examples"] = InterviewAnswer.objects.filter(
            question__owner=request.user, evidence__isnull=True, proposal__isnull=True,
        ).count()
        generation = CVGenerationForm(
            post_data if generating else None,
            initial={
                "language": (
                    post_data.get("cv_language") if action in {"preview_ai_cv", "save_ai_cv"}
                    else ai_content["language"] if ai_content else "es"
                ),
                "example": post_data.get("example", "") if post_data is not None else "",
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
            if editor.is_valid() and options.is_valid() and not visible_cv(editor, layout):
                editor.add_error(None, "Deja visible al menos una sección con contenido.")
            if not editor.errors and not options.errors:
                content = editor.content(profile, layout)
                if action == "save_ai_cv":
                    return save_prepared_cv(request, application, content)
                context.update(content, cv_sections=text_sections(content), show_preview=True)
        elif ai_content:
            editor = CVTextForm(initial=ai_content["text_sections"] | {
                "headline": ai_content["profile"]["headline"], "cv_language": ai_content["language"],
            })
        if generating:
            if post_data.get("cv_language"):
                editor = CVTextForm(post_data)
            if generation.is_valid() and options.is_valid():
                clarification = example = None
                if action == "enrich_ai_cv":
                    if not review or not review.get("enrichment_question"):
                        generation.add_error(None, "Vuelve a adaptar el CV para recuperar la pregunta.")
                    elif not generation.cleaned_data["example"]:
                        generation.add_error("example", "Escribe un ejemplo para incorporarlo al borrador.")
                    else:
                        example = {"answer": generation.cleaned_data["example"], "question": review["enrichment_question"]}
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
                            layout=layout, example=example,
                        )
                    except CVGenerationError as error:
                        generation.add_error(None, str(error))
                    else:
                        review_token = signing.dumps(review, salt=review_salt, compress=True)
                        editor = CVTextForm(initial=generated)
                        layout = layout | {"suggested_first": review.get("suggested_first", "")}
                        context["cv_options"] = CVOptionsForm(initial=layout)
                        if example:
                            generation = CVGenerationForm(initial={"language": generated["cv_language"]})
                            context["generation_form"] = generation
                        content = cv_text_content(profile, generated, layout)
                        context.update(content, cv_sections=text_sections(content), show_preview=True)
                    # The shared assessment can succeed even when drafting or fact-checking fails.
                    attach_application_fit(request, application)
        if review and review.get("question_id") != application.latest_review.get("question_id"):
            review = review | {"question": "", "question_id": ""}
        if editor:
            language = int(editor["cv_language"].value() == "en")
            context["editor_labels"] = {key: titles[language] for key, titles in SECTION_TITLES.items()}
            if not context.get("show_preview"):
                content = cv_text_content(profile, {key: editor[key].value() or "" for key in editor.fields}, layout)
                context.update(content, cv_sections=text_sections(content), show_preview=True)
        context.update(text_form=editor, adaptation_review=review, review_token=review_token)
    return render(request, "offers/application_detail.html", context)


def save_prepared_cv(request, application, content):
    with transaction.atomic():
        version = get_or_create_cv_version(
            application.offer_snapshot["posting_key"], application.title, application.company, content,
        )
        updated = Application.objects.filter(pk=application.pk, status=ApplicationStatus.INTERESTED).update(
            prepared_cv_version=version,
        )
        if not updated:
            transaction.set_rollback(True)
    if updated:
        messages.success(request, "CV guardado. Ya puedes descargar el PDF y enviarlo en el portal de empleo.")
    return redirect(reverse("application_detail", args=[application.pk]) + "#cv")
