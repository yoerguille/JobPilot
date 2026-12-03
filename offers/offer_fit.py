import hashlib
import json

from django.conf import settings

from .cv_ai import (
    APPLICATION_VERDICTS, FIT_INSTRUCTIONS, CVGenerationError, _object_schema,
    candidate_evidence, request_cv_response,
)
from .matching import posting_identity
from .models import OfferFitReview
from .role_context import vacancy_context


def offer_fit_payload(profile, match):
    candidate = candidate_evidence(profile) if profile else {}
    if not candidate:
        raise CVGenerationError("Añade algún proyecto, formación o experiencia a tu perfil para valorar el encaje.")
    if profile.location:
        candidate["location"] = profile.location

    offer = match["offer"]
    title = offer["title"]
    description = offer.get("description", "")
    payload = {
        "model": settings.OPENAI_CV_MODEL,
        "store": False,
        "max_output_tokens": 2000,
        "instructions": FIT_INSTRUCTIONS,
        "input": json.dumps({
            "candidate": candidate,
            "vacancy": {
                "title": title, "description": description,
                "company": offer["company"], "location": offer["location"],
            },
            "backend_task_notes": vacancy_context(title, description),
            "jobpilot_context": {
                key: match.get(key, "") for key in ("modality", "geography", "experience")
            },
        }, ensure_ascii=False, sort_keys=True),
        "text": {"format": {
            "type": "json_schema", "name": "offer_fit", "strict": True,
            "schema": _object_schema(
                verdict={"type": "string", "enum": list(APPLICATION_VERDICTS)},
                rationale={"type": "string"},
            ),
        }},
    }
    if payload["model"] == "gpt-5-mini" or payload["model"].startswith("gpt-5-mini-"):
        payload["reasoning"] = {"effort": "low"}

    cache_key = json.dumps([posting_identity(offer["url"]), payload], sort_keys=True)
    return hashlib.sha256(cache_key.encode()).hexdigest(), payload


def get_offer_fit(profile, match, *, generate=False):
    # Validate the profile before starting external research.
    fingerprint, payload = offer_fit_payload(profile, match)
    if generate and settings.OPENAI_API_KEY:
        from .learning import enrich_learning
        enrich_learning(match["offer"]["title"], match["offer"].get("description", ""))
        fingerprint, payload = offer_fit_payload(profile, match)
    cached = OfferFitReview.objects.filter(pk=fingerprint).first()
    if cached or not generate:
        return cached.review if cached else None
    if not settings.OPENAI_API_KEY:
        raise CVGenerationError("Configura OPENAI_API_KEY en el servidor para valorar el encaje.")

    try:
        result = request_cv_response(payload)
        verdict = result["verdict"]
        rationale = " ".join(result["rationale"].split())
        if verdict not in APPLICATION_VERDICTS or not 1 <= len(rationale.split()) <= 45:
            raise ValueError("Invalid fit review")
    except CVGenerationError as error:
        raise CVGenerationError("No se pudo analizar el encaje con OpenAI. " + str(error)) from error
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise CVGenerationError("OpenAI no devolvió un análisis de encaje válido. Inténtalo de nuevo.") from error

    review = {"verdict": verdict, "rationale": rationale}
    context = json.loads(payload["input"])["backend_task_notes"]
    if context.get("has_rejected_cards"):
        review["context_warning"] = (
            "Contexto técnico incompleto. Al valorar esta oferta, JobPilot descartó "
            "al menos una ficha técnica porque no superó la validación."
        )
    cached, _ = OfferFitReview.objects.get_or_create(pk=fingerprint, defaults={"review": review})
    return cached.review
