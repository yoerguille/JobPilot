"""Select occupational context without treating title matches as hiring criteria."""

import json
import re
from pathlib import Path


from .models import LearningResearch, TechnologyNote, TechnologyTask


CATALOG = json.loads(Path(__file__).with_name("role_knowledge.json").read_text(encoding="utf-8"))


def normalized(text):
    return " " + " ".join(re.findall(r"[^\W_]+", text.casefold())) + " "


def vacancy_context(title, description):
    title_words = normalized(title)
    vacancy_words = normalized(f"{title} {description}")
    roles = [role for role in CATALOG["roles"] if normalized(role["name"]) in title_words]
    # Prefer the specific title when both Junior Backend Developer and Backend Developer match.
    roles = [role for role in roles if not any(
        role != other and normalized(role["name"]) in normalized(other["name"]) for other in roles
    )]
    technologies = [
        item for item in CATALOG["technologies"]
        if any(normalized(term) in vacancy_words for term in [item["name"], *item["aliases"]])
    ]
    for note in TechnologyNote.objects.filter(published=True):
        if mentioned(note.name, f"{title} {description}"):
            technologies.append({"name": note.name, "tasks": note.tasks, "source": note.source})
    learning_tasks = []
    for task in TechnologyTask.objects.filter(enabled=True):
        terms = [task.technology, *task.aliases.split(",")]
        if any(mentioned(term.strip(), f"{title} {description}") for term in terms if term.strip()):
            learning_tasks.append({
                "technology": task.technology, "task": task.task, "ecosystem": task.ecosystem,
                "base_difficulty": task.difficulty, "prerequisites": task.prerequisites,
                "transferable_experience": task.transferable_experience,
                "rationale": task.rationale, "source": task.source,
            })
    from .learning import research_key
    research = LearningResearch.objects.filter(pk=research_key(title, description)).first()
    uncertainty = research.missing if research else []
    if research and research.status in {"running", "failed"} and not uncertainty:
        uncertainty = ["Información de aprendizaje pendiente de confirmar."]
    context = {"roles": roles, "technologies": technologies, "learning_tasks": learning_tasks,
               "learning_uncertainty": uncertainty}
    if research and research.has_rejected_cards:
        context["has_rejected_cards"] = True
    return context


def mentioned(name, text):
    return re.search(r"(?<![\w+#])" + re.escape(name) + r"(?![\w+#])", text, re.IGNORECASE) is not None


def record_unknown_technologies(names, title, description):
    known = {term.casefold() for item in CATALOG["technologies"]
             for term in (item["name"], *item["aliases"])}
    known.update(TechnologyTask.objects.filter(enabled=True).values_list("technology", flat=True))
    known = {name.casefold() for name in known}
    text = f"{title} {description}"
    for raw_name in names:
        name = " ".join(raw_name.split())
        if 0 < len(name) <= 100 and name.casefold() not in known and mentioned(name, text):
            TechnologyNote.objects.get_or_create(name__iexact=name, defaults={
                "name": name, "first_offer": title[:250],
            })
