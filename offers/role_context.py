"""Select occupational context without treating title matches as hiring criteria."""

import json
import re
from pathlib import Path


from .models import TechnologyNote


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
    return {"roles": roles, "technologies": technologies}


def mentioned(name, text):
    return re.search(r"(?<![\w+#])" + re.escape(name) + r"(?![\w+#])", text, re.IGNORECASE) is not None


def record_unknown_technologies(names, title, description):
    known = {term.casefold() for item in CATALOG["technologies"]
             for term in (item["name"], *item["aliases"])}
    text = f"{title} {description}"
    for raw_name in names:
        name = " ".join(raw_name.split())
        if 0 < len(name) <= 100 and name.casefold() not in known and mentioned(name, text):
            TechnologyNote.objects.get_or_create(name__iexact=name, defaults={
                "name": name, "first_offer": title[:250],
            })
