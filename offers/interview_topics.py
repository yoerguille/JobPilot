"""Build local interview prompts from confirmed facts and unresolved entry requirements."""

import re
from dataclasses import dataclass, field

from .clarification_facts import confirmed_facts
from .evidence import TECHNOLOGIES, examples
from .matching import normalize, posting_identity
from .models import Application, ApplicationStatus, Competency, LatestPostingFit, SearchSnapshot
from .recommendations import NEGATIVE, term_pattern


# Ask for the common task without making any suggested tool mandatory.
TASKS = (
    ("Resolución de incidencias", r"\b(?:incidencias?|incidents?|escalated support)\b",
     "Si has resuelto alguna incidencia, ¿cómo la investigaste y qué hiciste tú para solucionarla?"),
    ("Despliegue de servicios", r"\b(?:deploy(?:ments?|ing|ed)?|desplegar|despliegues?|puesta en produccion)\b",
     "¿Qué parte de un despliegue has realizado tú, si has participado en alguno?"),
    ("CI/CD", r"\b(?:ci\s?/\s?cd|continuous integration|integracion continua)\b",
     "¿Qué pasos de una integración o entrega continua has configurado o ejecutado tú?"),
    ("Pruebas de software", r"\b(?:pruebas (?:unitarias|de software|automatizadas)|testing|tests?|well[ -]tested)\b",
     "Piensa en una prueba de software que hayas preparado tú. ¿Qué caso comprobaste y qué resultado esperabas?"),
    ("Desarrollo backend", r"\b(?:back[ -]?end)\b",
     "¿Qué funcionalidad de servidor has construido y de qué parte te encargaste personalmente?"),
    ("Administración de bases de datos", r"\b(?:database administration|administracion de bases de datos)\b",
     "¿Qué tareas de administración de bases de datos has hecho personalmente?"),
    ("Análisis de requisitos", r"\b(?:analisis (?:funcional|de requisitos)|requirements analysis)\b",
     "¿Cómo convertiste una necesidad de un usuario en una funcionalidad concreta, si lo has hecho?"),
    ("Mantenimiento de código abierto", r"\b(?:open source|codigo abierto)\b",
     "¿Qué aportación has hecho a un proyecto de código abierto, si has participado en alguno?"),
    ("Contenedores", r"\b(?:container(?:s| images?)?|contenedores)\b",
     "¿Qué trabajo has realizado tú con contenedores?"),
    ("Núcleo del sistema operativo", r"\bkernel\b",
     "¿Qué tarea has realizado con el núcleo de un sistema operativo, si has trabajado con él?"),
)
TOOLS = {**{term: tech["name"] for term, tech in TECHNOLOGIES.items()},
         **{normalize(name): name for name in (
             "Excel", "PowerPoint", "Power BI", "Tableau", "Jira", "SAP", "Haskell", "Rust", "Java",
             "C++", "C#", "Go", "Ruby", "PHP", "asyncio", "Flutter", "Svelte", "PL/pgSQL", "PostgREST", "NATS",
         )}}
TECH_PATTERN = term_pattern(TOOLS)
ALTERNATIVES = re.compile(r"\b(?:o|or|either|alternatively|one of|alguna de|una de)\b")


@dataclass
class Topic:
    section: str
    target: str
    question: str
    trigger: str
    priority: int
    origin: str = ""
    kind: str = ""
    postings: dict = field(default_factory=dict)


def current_reviews():
    """Count a grouped posting once, including when saved through a different URL."""
    groups = []
    used = set()
    for app in Application.objects.only("title", "company", "status", "fit_review").prefetch_related("posting_keys"):
        keys = {row.pk for row in app.posting_keys.all()}
        used.update(keys)
        if app.status == ApplicationStatus.INTERESTED and keys:
            groups.append((keys, app.title, app.company, app.fit_review))
    snapshot = SearchSnapshot.objects.filter(pk=1).first()
    for match in snapshot.data.get("matches", []) if snapshot else []:
        offer = match["offer"]
        keys = {posting_identity(offer["url"]), *(posting_identity(url) for _, url in match.get("links", []))}
        if not used.intersection(keys):
            groups.append((keys, offer["title"], offer["company"], {}))
            used.update(keys)
    reviews = {row.pk: row for row in LatestPostingFit.objects.filter(
        pk__in=used,
    ).select_related("review")}
    for keys, title, company, saved in groups:
        latest = max((reviews[k] for k in keys if k in reviews), key=lambda r: r.updated_at, default=None)
        review = latest.review.review if latest else saved
        if review:
            yield min(keys), title, company, review


def tool_names(text):
    return list(dict.fromkeys(TOOLS[match.group()] for match in TECH_PATTERN.finditer(normalize(text))))


def requirement_topic(item):
    text = normalize(item["excerpt"])
    if item["area"] == "technology":
        tools = tool_names(text)
        if len(tools) == 1 and tools[0] != "CI/CD" and not ALTERNATIVES.search(text):
            name = tools[0]
            return name, Competency.Kind.TECHNOLOGY, technology_question(name)
    for name, pattern, prompt in TASKS:
        if re.search(pattern, text):
            kind = Competency.Kind.TECHNOLOGY if name == "CI/CD" else Competency.Kind.ACTIVITY
            return name, kind, prompt


def technology_question(name, project=""):
    if project:
        return f"En «{project}» aparece {name}. ¿Para qué lo usaste tú y con qué ayuda contaste?"
    return f"Si has usado {name}, ¿qué tarea realizaste y de qué parte te encargaste tú?"


def diagnosis_topics(profile, saved):
    topics = {}
    evidence = examples(profile)
    covered = {normalize(link.profile_competency.competency.name)
               for item in evidence for link in item.details}
    covered.update(normalize(fact.topic) for fact in confirmed_facts(profile))
    linked = {f"{key}:{pk}" for item in evidence for key, pk in (
        ("projects", item.project_id), ("experience", item.experience_id), ("education", item.education_id),
    ) if pk}
    descriptions = [saved["professional"]["summary"], saved["context"]["additional_context"]]
    for key, attribute in (("experience", "description"), ("projects", "contribution"), ("education", "description")):
        descriptions.extend(row[attribute] for row in saved[key])
    descriptions.extend(item.action for item in evidence if item.active)
    for line in saved["skills"]["skills"].splitlines():
        if len(line.split()) >= 5 or NEGATIVE.search(normalize(line)):
            descriptions.append(line)
    details = normalize("\n".join(descriptions))
    covered.update(normalize(name) for name in tool_names(details))
    for name, pattern, _ in TASKS:
        if not re.search(pattern, details):
            continue
        if name == "Pruebas de software" and not re.search(
            r"\b(?:caso de prueba|resultado esperado|expected result|test case|assert\w*|"
            r"comprobe que|verifique que|no (?:he|tengo|hice) .{0,30}pruebas)\b", details
        ):
            continue
        covered.add(normalize(name))

    if not saved["professional"]["headline"]:
        topics["headline"] = Topic("professional", "headline", "¿Qué título profesional describe el trabajo que buscas?",
                                   "El título ayuda a ordenar las recomendaciones.", 55)
    if not saved["languages"]["languages"]:
        topics["languages"] = Topic("languages", "languages", "¿Qué idiomas utilizas y qué nivel tienes en cada uno?",
                                    "Añade un idioma por línea. Puedes indicar el nivel con tus propias palabras.", 35)
    if not saved["skills"]["skills"] and not evidence and not saved["projects"] and not tool_names(details):
        topics["skills"] = Topic("skills", "skills", "¿Qué herramientas o técnicas has utilizado hasta ahora?",
                                 "Puedes incluir prácticas y estudios. Escribe una habilidad por línea.", 30)
    origins = {}
    for row in saved["projects"]:
        origin = f"projects:{row['id']}"
        if not row["contribution"] and origin not in linked:
            topics[origin] = Topic("projects", "contribution", f"En «{row['name']}», ¿qué hiciste tú personalmente?",
                                   "Separar tu aportación del resultado del equipo ayuda a valorar tu autonomía.", 65, origin)
        for line in row["technologies"].splitlines():
            if not NEGATIVE.search(normalize(line)):
                for name in tool_names(line):
                    origins.setdefault(name, (origin, row["name"]))
    for row in saved["experience"]:
        origin = f"experience:{row['id']}"
        if not row["description"] and origin not in linked:
            topics[origin] = Topic("experience", "description",
                                   f"Como {row['role']} en {row['company']}, ¿qué tarea hacías y con qué resultado?",
                                   "El puesto está guardado sin una descripción de tus responsabilidades.", 60, origin)
    for name in [*origins, *tool_names(saved["skills"]["skills"])]:
        if normalize(name) in covered:
            continue
        origin, project = origins.get(name, ("", ""))
        topics[f"technology:{normalize(name)}"] = Topic(
            "skills", name, technology_question(name, project),
            "Aparece en el perfil y falta un ejemplo de uso personal.", 25 if project else 20,
            origin, Competency.Kind.TECHNOLOGY,
        )

    for key, title, company, review in current_reviews():
        for item in review.get("requirements", []):
            if (item.get("kind") not in {"required", "gate"} or item.get("status") not in {"partial", "missing"}
                    or (item["kind"] != "gate" and item.get("importance") != "core")
                    or not item.get("excerpt") or item.get("area") not in {"technology", "duty"}):
                continue
            topic = requirement_topic(item)
            if not topic:
                continue
            name, kind, prompt = topic
            if normalize(name) in covered:
                continue
            fact = f"{kind}:{normalize(name)}"
            suggestion = topics.setdefault(fact, Topic("skills", name, prompt, "", 0, kind=kind))
            suggestion.postings[key] = {"title": title, "company": company, "excerpt": item["excerpt"]}
            suggestion.trigger = "Esta información podría aclarar si cumples un requisito principal."
            weight = 90 if item["kind"] == "gate" else {"check": 75, "low_priority": 15}.get(review.get("verdict"), 50)
            suggestion.priority = max(suggestion.priority, weight)
    for topic in topics.values():
        topic.priority += 100 * max(0, len(topic.postings) - 1)
    return topics, evidence
