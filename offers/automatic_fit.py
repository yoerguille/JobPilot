"""Bounded background assessments for the local Django application."""

import hashlib
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from django.conf import settings
from django.db import connections, transaction
from django.utils import timezone

from .applications import application_links
from .cv_ai import APPLICATION_VERDICTS, CVGenerationError
from .matching import posting_identity
from .models import ApplicationPosting, ApplicationStatus, AutomaticFit, CVProfile, OfferFitReview
from .offer_fit import fit_candidate, get_offer_fit, offer_fit_payload
from .recommendations import SHORTLIST_SIZE


logger = logging.getLogger(__name__)
executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="jobpilot-fit")
STAGES = {
    "queued": "En cola",
    "running": "Valorando el encaje",
}


def task_key(candidate, match):
    offer = match["offer"]
    data = [candidate, posting_identity(offer["url"]), offer["title"], offer.get("description", ""),
            offer["company"], offer["location"], match.get("modality"), match.get("geography"),
            match.get("experience"), settings.OPENAI_CV_MODEL]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def expired(task):
    minutes = 5 if task.state == "running" else 45
    return task.updated_at < timezone.now() - timedelta(minutes=minutes)


def current_reviews(profile, matches, candidate):
    keys = {}
    for match in matches:
        fingerprint, _ = offer_fit_payload(profile, match, candidate=candidate)
        keys[task_key(candidate, match)] = fingerprint
    cache = OfferFitReview.objects.in_bulk(keys.values())
    return {key: cache[fp].review for key, fp in keys.items() if fp in cache}


def fit_progress(matches):
    """Read the current shared verdicts and annotate just the visible shortlist."""
    if not matches:
        return {}
    profile = CVProfile.objects.get(pk=1)
    candidate = fit_candidate(profile)
    reviews = current_reviews(profile, matches, candidate)
    tasks = AutomaticFit.objects.in_bulk([task_key(candidate, m) for m in matches])
    active = failed = 0
    for match in matches:
        for field in ("fit_stage", "fit_error", "fit_review", "fit_verdict"):
            match.pop(field, None)
        key = task_key(candidate, match)
        task = tasks.get(key)
        if key in reviews:
            match["fit_review"] = reviews[key]
            match["fit_verdict"] = APPLICATION_VERDICTS[reviews[key]["verdict"]]
        elif task and task.state in STAGES and not expired(task):
            match["fit_stage"] = STAGES[task.state]
            active += 1
        elif task and task.state != "done":
            match["fit_error"] = task.error or "Se interrumpió el análisis. Puedes reintentarlo."
            failed += 1
    return {"active": active, "failed": failed, "complete": len(reviews), "total": len(matches)}


def schedule_fits(matches, limit):
    """Reserve new work on the request thread. Never contact OpenAI here."""
    if not matches or limit <= 0 or not settings.OPENAI_API_KEY:
        return 0
    profile = CVProfile.objects.get(pk=1)
    candidate = fit_candidate(profile)
    reviews = current_reviews(profile, matches, candidate)
    jobs = []
    for match in matches:
        key = task_key(candidate, match)
        if key in reviews:
            continue
        task, created = AutomaticFit.objects.get_or_create(pk=key, defaults={"state": "queued"})
        if not created:
            if task.state in STAGES and not expired(task):
                continue
            claimed = AutomaticFit.objects.filter(pk=key, updated_at=task.updated_at).update(
                state="queued", updated_at=timezone.now(), error="",
            )
            if not claimed:
                continue
        jobs.append((key, match))
        if len(jobs) >= min(limit, SHORTLIST_SIZE):
            break
    if jobs:
        transaction.on_commit(lambda: executor.submit(run_batch, jobs))
    return len(jobs)


def run_batch(jobs):
    try:
        for key, match in jobs:
            run_fit(key, match)
    finally:
        connections.close_all()


def run_fit(key, match):
    started = timezone.now()
    if not AutomaticFit.objects.filter(pk=key, state="queued").update(state="running", updated_at=started):
        return
    owned = AutomaticFit.objects.filter(pk=key, state="running", updated_at=started)
    try:
        profile = CVProfile.objects.get(pk=1)
        links = [posting_identity(url) for _, url in application_links(match)]
        submitted = ApplicationPosting.objects.filter(pk__in=links).exclude(
            application__status=ApplicationStatus.INTERESTED,
        ).exists()
        if submitted or task_key(fit_candidate(profile), match) != key:
            owned.delete()
            return
        get_offer_fit(profile, match, generate=True)
        owned.update(state="done", updated_at=timezone.now())
    except CVGenerationError as exc:
        owned.update(state="failed", updated_at=timezone.now(), error=str(exc))
    except Exception:
        logger.exception("Automatic fit failed for task %s", key)
        owned.update(state="failed", updated_at=timezone.now(), error="No se pudo completar la valoración.")
