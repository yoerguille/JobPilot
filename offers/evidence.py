"""Confirmed examples shared by profile editing, recommendations and AI consumers."""

from collections import defaultdict

from django.db.models import Prefetch
from django.utils import timezone

from .models import CompetencyEvidence, Evidence, competency_key
from .role_context import CATALOG


TECHNOLOGIES = {
    competency_key(term): item for item in CATALOG["technologies"]
    for term in (item["name"], *item["aliases"])
}


def examples(profile):
    if not profile or not profile.pk:
        return []
    links = CompetencyEvidence.objects.filter(profile_competency__profile=profile).select_related(
        "profile_competency__competency",
    ).order_by("pk")
    return list(profile.examples.select_related("experience", "project", "education").prefetch_related(
        Prefetch("links", queryset=links, to_attr="details"),
    ).order_by("pk"))


def confirmed_examples(profile):
    return [item for item in examples(profile) if item.active and item.details]


def covered_months(items):
    """Count distinct calendar months, never full-time or professional experience."""
    def number(date):
        return int(date[:4]) * 12 + int(date[-2:])

    intervals = []
    for item, link in items:
        end = link.last_used or (timezone.localdate().strftime("%Y-%m") if item.ongoing else item.ended)
        if len(item.started) != 7 or len(end) != 7:
            continue
        intervals.append((number(item.started), number(end)))
    total, last = 0, 0
    for start, end in sorted(intervals):
        total += max(0, end - max(start, last + 1) + 1)
        last = max(end, last)
    return total or None


def competency_summary(items):
    groups = defaultdict(list)
    for item in items:
        if item.active:
            for link in item.details:
                groups[link.profile_competency].append((item, link))
    summaries = []
    for group, pairs in groups.items():
        last_use = [link.last_used or item.ended for item, link in pairs]
        summaries.append({
            "name": group.competency.name, "kind": group.competency.get_kind_display(),
            "count": len(pairs), "months": covered_months(pairs),
            "last": max(last_use), "ongoing": any(item.ongoing and not link.last_used for item, link in pairs),
        })
    return sorted(summaries, key=lambda group: group["name"].casefold())


def example_excerpts(items, positions):
    """Keep the task and its limits together in one citable excerpt per skill."""
    result = {}
    for number, item in enumerate(items, start=1):
        prefix = ""
        for key, row_id in (("projects", item.project_id), ("experience", item.experience_id),
                            ("education", item.education_id)):
            if row_id:
                prefix = f"{key}.{positions[key][row_id]}."
                break
        base = [item.source_label, item.action]
        if item.contribution:
            base.append(f"Aportación personal: {item.contribution}")
        if item.outcome:
            base.append(f"Resultado: {item.outcome}")
        if item.period:
            base.append(item.period)
        if item.started:
            base.append(f"Desde {item.started}")
        if item.ended:
            base.append(f"Hasta {item.ended}")
        if item.ongoing:
            base.append("En curso")
        for index, link in enumerate(item.details, start=1):
            skill = link.profile_competency.competency
            parts = [*base, f"{skill.get_kind_display()}: {skill.name}", link.get_practice_display()]
            if link.task:
                parts.append(f"Tarea: {link.task}")
            if link.limits:
                parts.append(f"Límites: {link.limits}")
            if link.last_used:
                parts.append(f"Último uso: {link.last_used}")
            if link.confidence:
                parts.append(f"Respaldo: {link.get_confidence_display()}")
            result[f"{prefix}example.{number}.{index}"] = " · ".join(parts)
    return result
