"""Shortlist existing search results locally, without issuing fit verdicts."""

import re
from dataclasses import dataclass

from .applications import application_links
from .clarification_facts import Use, confirmed_facts
from .evidence import confirmed_examples
from .experience import experience_of
from .matching import JUNIOR_TITLE, normalize, posting_identity
from .models import ApplicationPosting, ApplicationStatus, CVProfile
from .personal_fit import personal_fit
from .role_context import CATALOG


SHORTLIST_SIZE = 10
LANGUAGES = ("Ruby", "Java", "C#", "C++", "PHP", "Rust", "Kotlin", "Scala", "Golang", "Swift")

# These are related areas of work, not equivalent qualifications.
AREAS = {
    "Backend": ("back end", "back-end"),
    "APIs": ("api",),
    "Integraciones": ("integracion de apis", "api integration", "api integrations", "integrations",
                      "integracion de sistemas", "systems integration"),
    "Automatización": ("automatizacion de procesos", "automation", "workflows"),
    "Análisis funcional": (
        "analista funcional", "functional analyst", "business analyst", "analisis de requisitos",
        "reglas de negocio", "business rules", "requirements analysis",
    ),
    "Comercio electrónico": ("e-commerce", "ecommerce"),
    "Gestión de pedidos": ("order management", "ciclo de pedidos"),
    "ERP": (),
    "Desarrollo web": ("web development", "web developer", "desarrollador web"),
    "Modelado de datos": ("data modeling", "data modelling", "modelado relacional"),
}
SUPPORTING = {
    "Git", "GitHub", "HTTP", "JSON", "Visual Studio Code", "Postman", "Docker", "Linux",
    "CSS3", "HTML5", "Bash", "CI/CD", "Object-Oriented Programming", "Unit Testing",
    "Integration Testing", "GitHub Actions",
}
SOFTWARE_ROLE = re.compile(
    r"\b(?:software|full[ -]?stack|desarrolladora?|developer|programadora?|programmer|"
    r"ingenier[oa] de desarrollo|product engineer(?:ing)?)\b"
)
NEGATIVE = re.compile(
    r"\b(?:no|sin|nunca|desconozco|never|not|without|aprendiendo|quiero aprender|want to learn)\b"
)
SPECIALIST = re.compile(r"\b(?:architect|arquitect[oa]|expert[oa]?|head of|lider|responsable de)\b")
SENIOR_REQUEST = re.compile(
    r"\b(?:experiencia senior|perfil senior|(?:buscamos|se busca|se requiere|looking for|hiring)"
    r"\s+(?:(?:un|una|a|an)(?:/a)?\s+)?senior|senior (?:software |backend )?engineer required)\b"
)
ENTRY_RANGE = re.compile(
    r"\b(?:experiencia (?:de |entre )?[01]\s*(?:[-–]|a|y)\s*[123] anos"
    r"|[01]\s*(?:[-–]|to)\s*[123] years (?:of )?experience)\b"
)


@dataclass(frozen=True)
class Signal:
    name: str
    source: str
    headline: bool = False
    coursework: bool = False


def term_pattern(terms):
    alternatives = "|".join(map(re.escape, sorted(terms, key=len, reverse=True)))
    return re.compile(r"(?<![\w+#])(?:" + alternatives + r")(?![\w+#])")


def term_index(profile):
    """Use whole terms, including custom short skills outside the technology catalog."""
    aliases = {
        normalize(term): item["name"] for item in CATALOG["technologies"]
        for term in (item["name"], *item["aliases"])
    }
    aliases.update({normalize(name): name for name in LANGUAGES})
    aliases.update({normalize(term): area for area, terms in AREAS.items() for term in (area, *terms)})
    known = term_pattern(aliases)
    for skill in re.split(r"[\n,;|]", profile.skills):
        skill = skill.strip()
        if (re.fullmatch(r"[\w+#.][\w+#. -]{1,39}", skill) and len(skill.split()) <= 3
                and not known.search(normalize(skill)) and not NEGATIVE.search(normalize(skill))):
            aliases.setdefault(normalize(skill), skill)
    return aliases, term_pattern(aliases)


def profile_signals(profile):
    if not profile:
        return {}
    aliases, pattern = term_index(profile)
    signals = {}

    def collect(text, source, **attributes):
        for clause in re.split(r"[\n;!?]|[.]\s+", normalize(text)):
            if NEGATIVE.search(clause):
                continue
            for hit in pattern.finditer(clause):
                name = aliases[hit.group()]
                signals.setdefault(name, Signal(name, source, **attributes))

    collect(profile.headline, "título profesional", headline=True)
    for project in profile.projects.all():
        collect(project.contribution, project.name)
        collect(project.technologies, project.name)
    for job in profile.experience.all():
        collect(job.role, job.company)
        collect(job.description, job.company)
    for example in confirmed_examples(profile):
        for link in example.details:
            skill = link.profile_competency.competency
            if NEGATIVE.search(normalize(skill.name)):
                continue
            name = aliases.get(normalize(skill.name), skill.name)
            for term in (skill.name, *skill.aliases):
                aliases.setdefault(normalize(term), name)
            study = link.practice == link.Practice.STUDY
            if name not in signals or (signals[name].coursework and not study):
                signals[name] = Signal(name, example.source_label, coursework=study)
    for fact in confirmed_facts(profile):
        if fact.use != Use.ABSENCE:
            collect(fact.statement, "aclaración del perfil")
    collect(profile.skills, "habilidades")
    collect(profile.summary, "resumen profesional")
    for study in profile.education.all():
        collect(study.qualification, "formación", coursework=True)
        collect(study.description, "formación", coursework=True)
    if "REST APIs" in signals:
        rest = signals["REST APIs"]
        signals.setdefault("APIs", Signal("APIs", rest.source, coursework=rest.coursework))
    return {term: signals[name] for term, name in aliases.items() if name in signals}


def shortlist(results, signals, submitted):
    """Rank the full snapshot once, before filtering by novelty. Preserve its order on ties."""
    for result in results:
        result.pop("recommendation", None)
    if not signals:
        return []
    pattern = term_pattern(signals)

    def terms(text):
        matches = (signals[hit.group()] for hit in pattern.finditer(text))
        return {signal for signal in matches if signal.name not in SUPPORTING}

    ranked = []
    for result in results:
        personal = result.get("personal_fit")
        if submitted.intersection(result["application_ids"]) or (personal and personal.conflicts):
            continue
        offer = result["offer"]
        title = normalize(offer["title"])
        description = normalize(offer.get("description", ""))
        direct = terms(title)
        shared = direct | terms(description)
        if any(s.name == "REST APIs" for s in shared):
            shared = {s for s in shared if s.name != "APIs" or s in direct}
        # A junior label, general tools or a passing mention in an unrelated role are insufficient.
        if not direct and not (SOFTWARE_ROLE.search(title) and shared):
            continue
        primary = {s for s in shared if s.headline}
        practical = {s for s in shared if not s.coursework}
        junior = bool(re.search(JUNIOR_TITLE, title))
        if not direct and len(shared) < 2 and not (junior or primary):
            continue
        # A headline match in the job title outweighs a longer list of incidental tools.
        score = 4 * bool(direct & practical) + 3 * bool(direct & primary) + min(len(primary), 2)
        score += 2 * min(len(practical), 3) + 2 * (not result["pending"])
        if junior:
            score += 9
        elif ENTRY_RANGE.search(description):
            score += 4
        if SPECIALIST.search(title) or SENIOR_REQUEST.search(description):
            score -= 14
        if (experience_of(description).minimum_years or 0) >= 4:
            score -= 6
        if score < 6:
            continue
        if personal:
            score += 2 * min(personal.preferred, 2)
        reasons = sorted(shared, key=lambda s: (s not in direct, not s.headline, s.coursework, s.name))
        ranked.append((score, result, [(s.name, s.source) for s in reasons[:3]]))

    selected, seen = [], set()
    for _, result, reasons in sorted(ranked, key=lambda row: -row[0]):
        offer = result["offer"]
        identity = (normalize(offer["company"]), re.sub(r"[\s-]", "", normalize(offer["title"])))
        if identity in seen:
            continue
        seen.add(identity)
        result["recommendation"] = reasons
        selected.append(result)
        if len(selected) == SHORTLIST_SIZE:
            break
    return selected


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
    profile = CVProfile.objects.filter(pk=1).first()
    preferences = list(profile.preferences.all()) if profile else []
    for result, group in keyed_results:
        result["personal_fit"] = personal_fit(result, preferences)
        result["posting_identity"] = posting_identity(result["offer"]["url"])
        result["application_ids"] = sorted({applications[key] for key in group if key in applications})
    signals = profile_signals(profile)
    return shortlist(results, signals, submitted), bool(signals)
