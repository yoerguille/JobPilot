from datetime import datetime
from urllib.parse import urlencode

from django.utils import timezone

from ..offer import Offer
from .common import (
    BoardError, as_text, cached_feed, fetch_json, html_to_text, is_posting_url, portal_request, validate_postings,
)


def expired(job):
    value = as_text(job.get("expiryDate"))
    if not value:
        return False
    try:
        expiry = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return timezone.is_aware(expiry) and expiry <= timezone.now()


@cached_feed(15 * 60)
def fetch_board(timeout):
    params = {"count": 100, "geo": "spain"}
    offers = {}
    cursors = set()
    for _ in range(10):
        request = portal_request("https://jobicy.com/api/jobs?" + urlencode(params))
        page = fetch_json(request, timeout)
        if not isinstance(page, dict) or page.get("success") is False:
            raise BoardError("Jobicy no devolvió una respuesta válida.")
        for job in validate_postings(page.get("jobs")):
            title = as_text(job.get("jobTitle"))
            url = as_text(job.get("url"))
            if not title or not is_posting_url(url) or expired(job):
                continue
            offers.setdefault(url, Offer(
                title=title, company=as_text(job.get("companyName")), source="Jobicy", url=url,
                description=html_to_text(job.get("jobDescription")), modality="remote",
                location=as_text(job.get("jobGeo")),
            ))
        if not page.get("hasMore"):
            return list(offers.values())
        cursor = as_text(page.get("nextCursor"))
        if not cursor or cursor in cursors:
            break
        cursors.add(cursor)
        params["cursor"] = cursor
    raise BoardError("No se pudo completar la paginación de Jobicy.")
