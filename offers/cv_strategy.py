"""Editorial planning over the candidate excerpts available for CV use."""

import re
import unicodedata
from collections import defaultdict
from difflib import SequenceMatcher

from django import forms


ORDER = ("summary", "projects", "skills", "experience", "education", "languages")
DEPTH = {"brief": 3, "balanced": 5, "extended": 6}
DEFAULTS = {"template": "professional", "focus": "auto", "length": "balanced"}


class CVOptionsForm(forms.Form):
    template = forms.ChoiceField(label="Plantilla", required=False, choices=[
        ("professional", "Profesional"), ("tech", "Tecnológica"), ("minimal", "Minimalista"),
    ])
    focus = forms.ChoiceField(label="Destacar primero", required=False, choices=[
        ("auto", "Según la oferta"), ("projects", "Proyectos"),
        ("experience", "Experiencia"), ("skills", "Habilidades"),
    ])
    length = forms.ChoiceField(label="Extensión", required=False, choices=[
        ("brief", "Breve"), ("balanced", "Equilibrada"), ("extended", "Detallada"),
    ])
    hidden_sections = forms.MultipleChoiceField(
        label="Ocultar en el PDF", required=False, widget=forms.CheckboxSelectMultiple,
        choices=zip(ORDER, ("Resumen", "Proyectos", "Habilidades", "Experiencia", "Formación", "Idiomas")),
    )
    suggested_first = forms.ChoiceField(required=False, widget=forms.HiddenInput, choices=[
        (key, key) for key in ("projects", "experience", "skills")
    ])

    def clean(self):
        data = super().clean()
        for key, value in DEFAULTS.items():
            data[key] = data.get(key) or value
        return data


def section_order(layout):
    order = list(ORDER)
    first = layout.get("focus")
    if first in ("auto", None):
        first = layout.get("suggested_first")
    if first in ("experience", "projects", "skills"):
        order.remove(first)
        order.insert(1, first)
    return [key for key in order if key not in layout.get("hidden_sections", [])]


def normalize(text):
    folded = unicodedata.normalize("NFKD", text.casefold())
    return " ".join(re.findall(r"[\w+#]+", "".join(c for c in folded if not unicodedata.combining(c))))


def project_name(name):
    return normalize(re.split(r"\s+[—–-]\s+| \| ", name, 1)[0])


def project_links(profile, text):
    links = {}
    headings = {project_name(line) for line in text.splitlines() if not line.startswith(("-", "*", "•"))}
    for name, url in profile.projects.exclude(url="").values_list("name", "url"):
        key = project_name(name)
        if key in headings and url.startswith(("https://", "http://")):
            links.setdefault(key, set()).add(url)
    return {key: next(iter(urls)) for key, urls in links.items() if len(urls) == 1}


def period_key(period):
    """Ignore imported duration suffixes and spelling variants of the same interval."""
    period = normalize(period.partition("·")[0])
    period = re.sub(r"\b(?:de|del)\b", "", period)
    period = re.sub(r"\bsept(?:iembre)?\b", "sep", period)
    return " ".join(period.split())


def possible_duplicate(section, name, org, period, seen):
    """Flag close imports for review without combining different degrees or employers."""
    ignore = {"estudios", "grado", "general", "practicas", "contrato", "master", "universidad"}
    words = terms(name) - ignore
    organizations = terms(org) - ignore
    for (group, employer, title), (_, fields) in seen.items():
        if group != section or not organizations.intersection(terms(employer) - ignore):
            continue
        # A translated degree may only share its university and start year.
        years = re.findall(r"\b(?:19|20)\d{2}\b", period)
        same_start = years and years[0] in fields.get("period", "")
        if (len(words.intersection(terms(title) - ignore)) >= 2
                or (section == "education" and same_start and len(organizations & terms(employer)) >= 2)):
            return fields
    return None


def prepare_sources(candidate):
    """Combine duplicate records only in the working copy. Preserve every distinct excerpt."""
    sources = candidate.copy()
    records = defaultdict(dict)
    for key, text in candidate.items():
        match = re.match(r"^(projects|education|experience)\.(\d+)\.(.+)", key)
        if match:
            records[match[1], match[2]][match[3]] = text
    seen, notes, conflicts = {}, [], set()
    for (section, index), fields in records.items():
        name = fields.get({"projects": "name", "education": "qualification", "experience": "role"}[section])
        if not name:
            continue
        org = normalize(fields.get("company", fields.get("institution", "")))
        identity = (section, org, project_name(name) if section == "projects" else normalize(name))
        if identity not in seen:
            if section != "projects" and (similar := possible_duplicate(section, name, org, fields.get("period", ""), seen)):
                dates = [record["period"] for record in (similar, fields) if record.get("period")]
                suffix = " · " + " / ".join(dates) if dates else ""
                notes.append(f"Posible duplicado de «{name}»{suffix}. Revisa si corresponde a la misma etapa.")
            seen[identity] = index, fields
            continue
        original, previous = seen[identity]
        if section == "projects" and (
            (fields.get("url") and previous.get("url") and fields["url"] != previous["url"])
            or (normalize(name) != normalize(previous["name"]) and
                identity[2] not in (normalize(name), normalize(previous["name"])))
        ):
            notes.append(f"Revisa si hay dos proyectos distintos con el nombre «{name}».")
            continue
        prefix, dest = f"{section}.{index}.", f"{section}.{original}."
        if fields.get("period") and previous.get("period"):
            if period_key(fields["period"]) == period_key(previous["period"]):
                sources[dest + "period"] = min((fields["period"], previous["period"]), key=len)
            else:
                notes.append(f"Revisa los periodos de «{name}» · {previous['period']} / {fields['period']}.")
                if section == "experience":
                    continue  # These could be separate stints at the same organization.
                conflicts.add(dest + "period")
            sources.pop(prefix + "period", None)
        notes.append(f"Se han reunido las aportaciones de dos registros de «{name}».")
        for key in list(sources):
            if key.startswith(prefix):
                value = sources.pop(key)
                target = dest + key[len(prefix):]
                if target not in sources:
                    sources[target] = value
                elif normalize(sources[target]) != normalize(value):
                    sources[f"{target}.alt{index}"] = value
        for key, value in fields.items():
            previous.setdefault(key, value)
    for key in conflicts:
        sources.pop(key, None)
    return sources, notes


def terms(text):
    stop = {"con", "los", "las", "para", "del", "una", "que", "por", "como", "experiencia",
            "and", "the", "with", "for", "experience", "our", "you", "from", "using", "trabajo"}
    return {word for word in normalize(text).split() if len(word) >= 3 and word not in stop}


def plan_content(candidate, targets, layout):
    duties = []
    scores = {"projects": 0, "experience": 0}
    excerpts = {key: terms(value) for key, value in candidate.items()
                if not key.endswith((".url", ".period")) and key not in {"location", "languages"}}
    for key, task in sorted(targets.items(), key=lambda pair: pair[1]["priority"]):
        words = terms(task["work"])
        hits = {source: len(words & tokens) for source, tokens in excerpts.items() if words & tokens}
        ranked = sorted(hits, key=hits.get, reverse=True)
        for group in scores:
            best = max((hits[s] for s in hits if s.startswith(group + ".")), default=0)
            scores[group] += best * (4 - task["priority"])
        duties.append({"target": key, **task, "suggested_sources": ranked[:5]})
    first = max(scores, key=scores.get)
    if not any(k.startswith(first + ".") for k in candidate):
        first = "experience" if any(k.startswith("experience.") for k in candidate) else "skills"
    length = layout.get("length", "balanced")
    return {"priorities": duties, "suggested_first": first, "order": section_order(layout | {"suggested_first": first}),
            "length": length, "max_highlights": DEPTH[length]}


def review_content(plan, claims, notes, candidate=None):
    """Offer editorial hints without treating keyword matches as proof of proficiency."""
    used = {ref["source"] for claim in claims for ref in claim["evidence"]}
    covered = {claim.get("target") for claim in claims}
    duties = [item for item in plan["priorities"] if item["target"] != "role" and item["priority"] == 1]
    if not duties:
        duties = [item for item in plan["priorities"] if item["target"] == "role"]
    missing = [item for item in duties if item["work"] not in covered and not used.intersection(item["suggested_sources"])]
    hints = list(notes)
    for item in missing[:2]:
        hints.append(f"Podrías desarrollar un ejemplo para «{item['work'][:160]}».")
    lines = [normalize(c["line"])[:300] for c in claims if c["section"] in {"summary", "experience", "projects"}][:60]
    if any(len(line) > 35 and SequenceMatcher(None, line, other).ratio() >= .85
           for i, line in enumerate(lines) for other in lines[:i]):
        hints.append("Hay frases muy parecidas. Usa el resumen para destacar el impacto y los detalles para explicar cómo.")
    unused = dict.fromkeys(s for item in duties for s in item["suggested_sources"]
                           if s not in used and (".contribution" in s or ".description" in s))
    for source in list(unused)[:2]:
        if candidate and source in candidate:
            hints.append(f"También podrías destacar «{candidate[source][:180]}».")
    task = (missing or duties)[0]["work"][:160].rstrip(". ")
    question = (f"Para «{task}», ¿qué hiciste en un proyecto o empleo y qué conseguiste?" if missing else
                f"Pensando en «{task}», ¿qué resultado o dificultad concreta destacarías de tu trabajo?")
    return {"priorities": duties[:4], "hints": hints, "enrichment_question": question,
            "suggested_first": plan["suggested_first"]}
