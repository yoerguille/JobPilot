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
Classify the employer's expectations BEFORE comparing with the profile. Separate what the
person must bring on arrival from the work they may do later. Importance describes how central
the work is, kind describes whether it must already be demonstrated. Use these distinctions:
- required: a real entry prerequisite or main deliverable requiring independent practice.
  Include the fundamental work or skills required on entry even in junior roles. Capture explicit
  experience ranges, access conditions and education alternatives when material.
- learnable: future work with mentoring, training, team-dependent assignments or assistance
  where prior practice is optional. Cite the clue in your explanation. When an employer lists
  prior experience as desirable and expects the hire to help with that task, classify the work
  as learnable and prior experience as preferred. Neither is a reason to downgrade or ask for
  past practice. A junior title alone does not make specialized independent work learnable.
- preferred: optional extras. Use unclear when the posting leaves the expectation ambiguous.
Read across the whole posting. If placement depends on interviews, the job offers multiple
tracks or the person may work on any of several domains, assess the common entry criteria.
Do not demand every team's specialization. A duty on a possible track is learnable unless
the employer separately requires it of all applicants.
Before assigning kind, copy into entry_excerpt a short verbatim quote proving the employer
requires this specific prior skill, experience, or autonomous ownership on arrival. Use an
empty string when there is no such evidence. A description of what the team does, a list of
future responsibilities, a title or a preference is insufficient. Do not copy a requirement
about one skill to justify another. Explain any relevant alternative route in Spanish.
Use core for the entry skills and outcomes that define the job. A required tool can be supporting.
Compare building an application with maintaining the underlying engine, driver or public library.
Using a component is only adjacent experience for developing its internals. Mark a large gap
on the required core duty when concrete adjacent evidence is far from the specialized work.
This warrants low_priority even if the answer to a clarification could change it. A narrower
undocumented operation on otherwise demonstrated work is uncertain, not a large gap.
Recommend apply when the entry work is proven and only learnable duties or minor gaps remain.
Explain the deciding evidence in Spanish without predicting rejection or naming a verdict.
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
            excerpt={"type": "string"}, entry_excerpt={"type": "string"},
            kind=choice(REQUIREMENT_KINDS), area=choice(AREAS),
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
        entry = " ".join(item.get("entry_excerpt", "").split())
        if entry and entry not in " ".join(data["vacancy"]["description"].split()):
            entry = ""
        refs = evidence_refs(item["evidence"], candidate)
        if item["status"] in {"supported", "partial"}:
            refs = [ref for ref in refs if not ref["source"].startswith("absence.")]
        status = item["status"] if refs else "missing"
        gap = "unknown" if status == "missing" else "none" if status == "supported" else item["gap"]
        requirements.append({
            "excerpt": excerpt, "entry_excerpt": entry if item["kind"] in {"gate", "required"} else "",
            "kind": item["kind"], "kind_label": REQUIREMENT_KINDS[item["kind"]],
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
    # A demonstrable distance from the entry work is different from a blank profile field.
    entry_work = [r for r in required if r["importance"] == "core" and r["area"] in {"duty", "technology"}]
    proven_duty = any(r["area"] == "duty" and r["status"] == "supported" for r in entry_work)
    distant = [r for r in entry_work if r["status"] == "partial" and r["gap"] == "large"]
    if distant and proven_duty and not any(r.get("entry_excerpt") for r in distant):
        return "check", 3, "Demuestras parte del trabajo principal. Falta confirmar si la otra tarea se exige de entrada."
    if distant:
        return "low_priority", 2, "La experiencia relacionada queda lejos del trabajo principal exigido al incorporarse."

    proven_work = any(r["status"] == "supported" for r in entry_work)
    if proven_work and all(r["kind"] != "gate" and r["gap"] == "small" for r in unresolved):
        if any(r["kind"] == "learnable" and r["status"] != "supported" for r in requirements):
            return "apply", 4, "Demuestras la base exigida. Hay tareas que puedes aprender en el puesto."
        if not unresolved:
            return "apply", 5, "Hay evidencia para todos los requisitos evaluados, sin contar preferencias."
        return "apply", 4, "La tarea principal está acreditada y las brechas restantes son pequeñas."

    # A missing operating detail can be clarified when another part of the central task is proven.
    unknown_duty = any(r["area"] == "duty" and r["status"] == "missing" for r in entry_work)
    material_gap = any(r["status"] == "not_met" or r["gap"] == "large" for r in unresolved)
    if verdict == "low_priority" and proven_duty and unknown_duty and not material_gap:
        return "check", 3, "Has demostrado parte de la tarea principal y queda otra por confirmar."
    if not required:
        return "check", 3, "La oferta no concreta qué debes acreditar al incorporarte."
    if verdict == "low_priority":
        return verdict, 2, "La experiencia acreditada queda lejos de la responsabilidad principal."
    if any(r["kind"] == "gate" or (r["importance"] == "core" and r["gap"] != "small") for r in unresolved):
        return "check", 3, "Queda por acreditar al menos un requisito principal o de acceso."
    if verdict == "check":
        return "check", 3, "Hay indicios de encaje y falta confirmar el alcance del puesto."
    if unresolved:
        return "apply", 4, "Hay evidencia de la tarea principal y quedan aspectos secundarios o asumibles."
    return "apply", 5, "Hay evidencia para todos los requisitos evaluados, sin contar preferencias."
