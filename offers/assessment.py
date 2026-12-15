"""Ground the assessment in advertised requirements and candidate evidence."""

from .cv_ai import MATCH_STATUSES, REQUIREMENT_KINDS, _object_schema, _reference_schema, evidence_refs


AREAS = {
    "sector": "Conocimiento del sector", "duty": "Tarea", "technology": "Tecnología",
    "education": "Formación", "eligibility": "Condición de acceso", "other": "Otro",
}
IMPORTANCE = {"core": "Principal", "supporting": "Complementario"}
GAPS = {"none": "Sin brecha", "small": "Pequeña", "medium": "Media", "large": "Grande", "unknown": "Por confirmar"}

ASSESSMENT_INSTRUCTIONS = """
Before deciding, identify up to ten distinct requirements that affect the decision. For each,
quote a short continuous excerpt exactly from the vacancy and give a brief Spanish explanation.
Respect required versus desirable headings. A required qualification is not automatically
a gate. Reserve gate for explicitly non-negotiable access conditions. Separate prior knowledge
of a sector's processes, terminology or systems from professional experience in that sector.
Prior domain knowledge explicitly required for the main assignment is a core sector requirement,
even for junior roles with no stated years. Desirable sector experience remains preferred.
Ask about knowledge, including study or coursework, when only knowledge is requested.
If the candidate explicitly confirms no such prior knowledge, mark that requirement not_met.
This material mismatch warrants low_priority, even with transferable skills. Do not claim
automatic rejection. Do not infer this gap from a missing profile entry or missing task card.
Never downgrade for sector context alone, preferred skills or training provided on the job.
Separate unrelated gaps, but group alternative tools for the same task. Assess gap size using the
distance to performing the required work, not the number of missing tools. Use unknown if unclear.
Use supported for direct proof, partial for related evidence, missing for unknown and not_met
only for an explicit contradiction. Cite exact candidate keys. Use offer_clarification only
when the candidate answered. Never treat years of tool use as proof of advanced proficiency.
Return a short Spanish CV strategy focused on demonstrated strengths relevant to the main work.
Select up to six candidate keys with the most persuasive concrete examples from work,
projects or education. Prefer specific responsibilities, scale and results over skill lists.
This strategy is guidance, never new evidence. Do not recommend unsupported claims.
"""


def assessment_schema(candidate):
    def choice(values):
        return {"type": "string", "enum": list(values)}

    evidence = {"type": "array", "items": _reference_schema([*candidate, "offer_clarification"]), "maxItems": 6}
    return {
        "requirements": {"type": "array", "maxItems": 10, "items": _object_schema(
            excerpt={"type": "string"}, kind=choice(REQUIREMENT_KINDS), area=choice(AREAS),
            importance=choice(IMPORTANCE), status=choice(MATCH_STATUSES), gap=choice(GAPS),
            explanation={"type": "string"}, evidence=evidence,
        )},
        "strategy": _object_schema(focus={"type": "string"}, evidence=evidence),
    }


def assess_requirements(result, data, verdict):
    candidate = data["candidate"]
    vacancy = [" ".join(value.split()) for value in data["vacancy"].values()]
    items = result["requirements"]
    if not isinstance(items, list) or len(items) > 10:
        raise ValueError("Invalid requirements")
    requirements = []
    for item in items:
        excerpt = " ".join(item["excerpt"].split())
        if not excerpt or not any(excerpt in field for field in vacancy):
            raise ValueError("Requirement not found in vacancy")
        refs = evidence_refs(item["evidence"], candidate)
        status = item["status"] if refs else "missing"
        gap = "unknown" if status == "missing" else "none" if status == "supported" else item["gap"]
        requirements.append({
            "excerpt": excerpt, "kind": item["kind"], "kind_label": REQUIREMENT_KINDS[item["kind"]],
            "area": item["area"], "area_label": AREAS[item["area"]],
            "importance": item["importance"], "importance_label": IMPORTANCE[item["importance"]],
            "status": status, "status_label": MATCH_STATUSES[status],
            "gap": gap, "gap_label": GAPS[gap], "evidence": refs,
            "explanation": item["explanation"].strip() if status == item["status"] else "",
        })

    strategy = result["strategy"]
    verdict, stars, reason = rate_fit(verdict, requirements)
    return {
        "verdict": verdict, "fit_stars": stars, "rating_reason": reason, "requirements": requirements,
        "strategy": {"focus": strategy["focus"].strip(), "evidence": evidence_refs(strategy["evidence"], candidate)},
    }


def rate_fit(verdict, requirements):
    """Prefer confirmed facts over uncertainty. Preferences never cost stars."""
    required = [r for r in requirements if r["kind"] in {"gate", "required"}]
    unresolved = [r for r in required if r["status"] != "supported"]
    if any(r["kind"] == "gate" and r["status"] == "not_met" for r in unresolved):
        return "low_priority", 1, "Hay una incompatibilidad confirmada con una condición excluyente."
    for item in unresolved:
        if item["importance"] != "core" or item["status"] != "not_met":
            continue
        if item["area"] == "sector":
            return "low_priority", 2, "Falta el conocimiento previo del sector que pide el puesto."
        if item["gap"] == "large":
            return "low_priority", 2, "Hay una brecha importante confirmada en una tarea principal."
    substantial = {r["excerpt"] for r in unresolved if r["importance"] == "core"
                   and r["status"] == "not_met" and r["gap"] == "medium"}
    if len(substantial) >= 2:
        return "low_priority", 2, "Coinciden varias brechas confirmadas en requisitos principales."
    # A missing operating detail can be clarified when another part of the central task is proven.
    core_duties = [r for r in required if r["area"] == "duty" and r["importance"] == "core"]
    proven_duty = any(r["status"] == "supported" for r in core_duties)
    unknown_duty = any(r["status"] == "missing" for r in core_duties)
    material_gap = any(r["status"] == "not_met" or r["gap"] == "large" for r in unresolved)
    if verdict == "low_priority" and proven_duty and unknown_duty and not material_gap:
        return "check", 3, "Has demostrado parte de la tarea principal y queda otra por confirmar."
    if verdict == "low_priority":
        return verdict, 2, "La experiencia acreditada queda lejos de la responsabilidad principal."
    if any(r["kind"] == "gate" or (r["importance"] == "core" and r["gap"] != "small") for r in unresolved):
        return "check", 3, "Queda por acreditar al menos un requisito principal o de acceso."
    if verdict == "check" or not required:
        return "check", 3, "Hay indicios de encaje y falta confirmar el alcance del puesto."
    if unresolved:
        return "apply", 4, "Hay evidencia de la tarea principal y quedan aspectos secundarios o asumibles."
    return "apply", 5, "Hay evidencia para todos los requisitos evaluados, sin contar preferencias."
