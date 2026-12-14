from ..offer import Offer
from .common import as_text, cached_feed, fetch_json, html_to_text, is_posting_url, portal_request, validate_postings


@cached_feed(6 * 60 * 60)
def fetch_board(timeout):
    payload = fetch_json(portal_request("https://remotive.com/api/remote-jobs"), timeout)
    jobs = validate_postings(payload.get("jobs") if isinstance(payload, dict) else None)
    offers = []
    for job in jobs:
        title, url = as_text(job.get("title")), as_text(job.get("url"))
        if not title or not is_posting_url(url):
            continue
        offers.append(Offer(
            title=title, company=as_text(job.get("company_name")), source="Remotive", url=url,
            location=as_text(job.get("candidate_required_location")), modality="remote",
            description=html_to_text(job.get("description")),
        ))
    return offers
