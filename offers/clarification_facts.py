"""Expose only confirmed, scoped statements to profile consumers."""

import re

from .matching import normalize
from .models import ClarificationProposal


Use = ClarificationProposal.Use
UNCERTAIN = re.compile(
    r"\b(?:no (?:se(?: si|[.!?]*$)|recuerdo|estoy segur[oa]|consta|lo se|podria confirmar)|"
    r"sin confirmar|no hay (?:informacion|evidencia)|not sure|unknown|i don['’]t know)\b"
)
NEGATED = re.compile(
    r"\b(?:no|nunca|jamas|ningun[oa]?|nada de|carezco|desconozco|sin (?:experiencia|conocimientos?|practica|haber)|"
    r"never|not|haven['’]t|don['’]t|didn['’]t|without experience|lack of experience)\b"
)


def restricted_text(text):
    value = normalize(text)
    return bool(UNCERTAIN.search(value) or NEGATED.search(value))


def confirmed_facts(profile):
    if not profile or not profile.pk:
        return []
    return list(profile.clarifications.filter(confirmed=True).order_by("pk"))


def fact_excerpts(facts, *, for_cv=False):
    excerpts = {}
    for fact in facts:
        if for_cv and (fact.use != Use.CV or restricted_text(f"{fact.topic} {fact.statement}")):
            continue
        prefix, label = ("absence", "Ausencia confirmada") if fact.use == Use.ABSENCE else (
            "clarification", "Experiencia confirmada"
        )
        excerpts[f"{prefix}.{len(excerpts) + 1}"] = f"{label} · {fact.topic}: {fact.statement}"
    return excerpts
