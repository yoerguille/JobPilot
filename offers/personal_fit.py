"""Evaluate confirmed job preferences locally, independently of candidate evidence."""

import re
from dataclasses import dataclass

from .matching import MODALITY_LABELS, SPAIN, modality_of, normalize
from .models import ProfilePreference
from .preference_pay import compare_pay, pay_label


Dimension = ProfilePreference.Dimension
Importance = ProfilePreference.Importance
Scope = ProfilePreference.Scope
OPTIONS = {
    Dimension.MODE: {key: label for key, label in MODALITY_LABELS.items() if key != "unknown"},
    Dimension.TRAVEL: {"none": "Sin viajes", "occasional": "Viajes ocasionales", "frequent": "Viajes frecuentes"},
    Dimension.RELOCATION: {"required": "Traslado obligatorio", "none": "Sin traslado obligatorio"},
    Dimension.AVAILABILITY: {"immediate": "Inmediata", "flexible": "Fecha flexible"},
}
CONDITIONS = {
    Dimension.TRAVEL: {
        "none": r"sin viajes|no (?:se requiere viajar|requiere viajes|travel(?: required)?)",
        "occasional": (
            r"viajes (?:ocasionales|puntuales|esporadicos)|viajar (?:ocasionalmente|puntualmente)|occasional travel|"
            r"viajar (?:hasta )?(?:una vez|(?:dos|tres|cuatro|[2-4]) veces) al ano|"
            r"travel (?:globally |internationally )?(?:up to )?(?:once|twice|(?:[1-4]|three|four) times) "
            r"(?:a year|per year|annually)"
        ),
        "frequent": r"viajes (?:frecuentes|habituales|semanales)|viajar con frecuencia|frequent travel|travel weekly",
    },
    Dimension.RELOCATION: {
        "none": r"sin (?:necesidad de )?(?:traslado|reubicacion)|no relocation required|relocation (?:is )?not required",
        "required": r"(?:traslado|reubicacion) obligatori[oa]|(?:imprescindible|obligatorio) (?:trasladarse|reubicarse)|"
                    r"must relocate|relocation (?:is )?required",
    },
    Dimension.AVAILABILITY: {
        "immediate": r"incorporacion inmediata|inicio inmediato|immediate start|start immediately|start date:\s*asap",
        "flexible": r"(?:incorporacion|fecha de (?:incorporacion|inicio)) (?:flexible|a convenir)|flexible start date",
    },
}
TRAVEL_EXPECTED = re.compile(
    r"\b(?:disponibilidad para viajar|se requiere viajar|viajes obligatorios|must travel|travel (?:is )?required|"
    r"(?:willing|able|ability) to travel|travel (?:up to )?\d+ (?:to \d+ )?weeks|"
    r"travel (?:at least twice|several times) a year)\b"
)
ALIASES = {
    "backend": ("back end", "back-end"),
    "frontend": ("front end", "front-end"),
    "analista funcional": ("functional analyst",),
    "sanidad": ("sanitario", "sanitaria", "salud", "healthcare"),
    "banca": ("bancario", "bancaria", "banking"),
    "espana": ("spain",),
    "sevilla": ("seville",),
}
CITIES = {normalize(city) for city in SPAIN[2:SPAIN.index("Canarias")]}
SECTOR_CONTEXT = re.compile(
    r"\b(?:sector|industria|cliente|proyecto|empresa|ambito|area|entidad|compania|mercado|"
    r"industry|client|project|company|domain)\b"
)
LEARNING_CONTEXT = re.compile(
    r"\b(?:formacion (?:continua(?:da)?|interna|gratuita|en|sobre)|plan de formacion|aprender(?:as)?|"
    r"aprendizaje|cursos?|capacitacion|training|learn|learning|mentoria)\b"
)
UNKNOWN = "El anuncio no lo concreta."


@dataclass(frozen=True)
class PersonalFit:
    label: str
    details: list
    conflicts: int
    preferred: int
    pending: int


def preference_label(item):
    if item.dimension == Dimension.PAY:
        return pay_label(item)
    options = OPTIONS.get(item.dimension, {})
    return " o ".join(options.get(value, value) for value in item.values)


def mode_of(match):
    offer = match["offer"]
    mode = offer.get("modality") or match.get("modality")
    for code, label in OPTIONS[Dimension.MODE].items():
        if mode in (code, label):
            return code
    title, location, description = (normalize(offer.get(key, "")) for key in ("title", "location", "description"))
    explicit = re.search(r"\b(?:modalidad|modelo de trabajo|work mode)\s*[:\-]?\s*"
                         r"(presencial|remot[oa]|hibrid[oa]|remote|hybrid|on-site)\b", description)
    if explicit:
        return modality_of(explicit[1], "", "")
    return modality_of(title, location, description)


def mentions(value, text):
    alternatives = (value, *ALIASES.get(value, ()))
    return any(re.search(rf"(?<![\w+#]){re.escape(term)}(?![\w+#])", text) for term in alternatives)


def compare_location(item, offer, mode):
    place = offer.get("location", "")
    location = normalize(place)
    values = [normalize(value) for value in item.values]
    if mode == "remote" and not any(value in ("espana", "spain") for value in values):
        return None, "Confirma desde dónde se permite trabajar en remoto."
    if re.search(r"\b(?:excepto|except|excluding|excluye)\b", location):
        return None, "Confirma las restricciones de ubicación."
    if any(mentions(value, location) for value in values):
        return True, f"Ubicación anunciada · {place}"
    # A country or region alone does not establish a different city.
    cities = {city for city in CITIES if mentions(city, location)}
    if len(cities) > 1:
        return None, f"Confirma la sede · {place}"
    if mode in ("hybrid", "onsite") and cities and set(values).issubset(CITIES):
        return False, f"Ubicación anunciada · {place}"
    return None, f"Confirma la ubicación · {place}" if place else UNKNOWN


def compare(item, match, mode):
    offer = match["offer"]
    dimension = item.dimension
    if dimension == Dimension.MODE:
        return (mode in item.values, MODALITY_LABELS[mode]) if mode != "unknown" else (None, UNKNOWN)
    if dimension == Dimension.LOCATION:
        return compare_location(item, offer, mode)
    description = offer.get("description", "")
    if dimension == Dimension.PAY:
        return compare_pay(item, description)
    text = normalize(description)
    if dimension in CONDITIONS:
        found = {}
        for key, pattern in CONDITIONS[dimension].items():
            for hit in re.finditer(rf"\b(?:{pattern})\b", text):
                if not re.search(r"\b(?:no|sin|not|without|ningun)(?: se (?:exige|requiere))? $", text[:hit.start()]):
                    found[key] = description[hit.start():hit.end()]
        if len(found) == 1:
            key = next(iter(found))
            return key in item.values, f"«{found[key]}»"
        if not found and dimension == Dimension.TRAVEL:
            travel = TRAVEL_EXPECTED.search(text)
            if travel and not re.search(r"\b(?:no|not|sin|without)\s+$", text[:travel.start()]):
                reason = f"Se piden viajes. Confirma la frecuencia · «{description[travel.start():travel.end()]}»"
                if item.values == ["none"]:
                    return False, reason
                return None, reason
        return None, UNKNOWN if not found else "Hay varias condiciones posibles."
    candidates = [offer["title"]] if dimension != Dimension.LEARNING else []
    if dimension != Dimension.ROLE:
        candidates.extend(re.split(r"[\n;!?]|[.]\s+", description))
    for phrase in candidates:
        excerpt = normalize(phrase)
        if re.search(r"\b(?:no|sin|not|without|excepto|excluding)\b", excerpt):
            continue
        if dimension == Dimension.SECTOR and phrase != offer["title"]:
            if re.search(r"\b(?:seguro de salud|experiencia (?:previa )?en|health insurance)\b", excerpt):
                continue
            contexts = SECTOR_CONTEXT.finditer(excerpt)
        elif dimension == Dimension.LEARNING:
            if re.search(r"\b(?:requisitos?|experiencia|obligatori[oa]|exige|requirements?|required)\b", excerpt):
                continue
            contexts = LEARNING_CONTEXT.finditer(excerpt)
        else:
            contexts = [None]
        for context in contexts:
            start = max(0, context.start() - 32) if context else 0
            end = context.end() + 55 if context else len(phrase)
            if any(mentions(normalize(value), excerpt[start:end]) for value in item.values):
                return True, f"El anuncio menciona «{phrase[start:end].strip()}»."
    return None, "No se ha podido confirmar en el anuncio."


def personal_fit(match, preferences):
    if not match or not preferences:
        return None
    mode = mode_of(match)
    details = []
    conflicts = preferred = pending = matches = 0
    for item in preferences:
        if item.scope != Scope.ALL and mode == "unknown":
            found, reason = None, "Falta la modalidad para saber si se aplica esta preferencia."
        elif item.scope not in (Scope.ALL, mode) and not (item.scope == Scope.OFFICE and mode in ("hybrid", "onsite")):
            continue
        else:
            found, reason = compare(item, match, mode)
        if found is None:
            pending += 1
            status = "Por confirmar"
        elif found != (item.importance == Importance.EXCLUDED):
            matches += 1
            preferred += item.importance == Importance.PREFERRED
            status = "Se cumple"
        elif item.importance == Importance.PREFERRED:
            status = "No coincide"
        else:
            conflicts += 1
            status = "Incompatible"
        details.append({
            "dimension": item.get_dimension_display(), "importance": item.get_importance_display(),
            "scope": item.get_scope_display() if item.scope != Scope.ALL else "",
            "value": preference_label(item), "status": status, "reason": reason,
        })
    if not details:
        return None
    if conflicts:
        label = "Incompatible"
    elif pending:
        label = "Pendiente de confirmar"
    elif matches == len(details):
        label = "Compatible"
    else:
        label = "Compatibilidad parcial"
    return PersonalFit(label, details, conflicts, preferred, pending)
