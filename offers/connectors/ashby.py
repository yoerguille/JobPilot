from urllib.parse import quote
from urllib.request import Request

from ..offer import Offer
from .common import as_text, fetch_json, html_to_text, is_posting_url, validate_postings


WORKPLACE_TYPES = {"OnSite": "onsite", "Remote": "remote", "Hybrid": "hybrid"}


def location_text(job):
    secondary = job.get("secondaryLocations")
    locations = [job]
    if isinstance(secondary, list):
        locations.extend(item for item in secondary if isinstance(item, dict))
    labels = []
    for location in locations:
        label = as_text(location.get("location"))
        address = location.get("address")
        if isinstance(address, dict):
            postal = address.get("postalAddress", address)
            if isinstance(postal, dict):
                country = as_text(postal.get("addressCountry"))
                if country.upper() in {"ES", "ESP"}:
                    country = "Spain"
                if country and country.casefold() not in label.casefold():
                    label = f"{label}, {country}" if label else country
        if label:
            labels.append(label)
    return " / ".join(dict.fromkeys(labels))


def fetch_board(token, company, timeout):
    endpoint = f"https://api.ashbyhq.com/posting-api/job-board/{quote(token, safe='')}"
    request = Request(endpoint, headers={"User-Agent": "JobPilot/1.0 (local job search)", "Accept": "application/json"})
    payload = fetch_json(request, timeout)
    jobs = validate_postings(payload.get("jobs") if isinstance(payload, dict) else None)
    offers = []
    for job in jobs:
        title, url = as_text(job.get("title")), as_text(job.get("jobUrl"))
        if job.get("isListed") is not True or not title or not is_posting_url(url):
            continue
        offers.append(Offer(
            title=title, company=company, location=location_text(job), source="Ashby", url=url,
            description=as_text(job.get("descriptionPlain")) or html_to_text(job.get("descriptionHtml")),
            modality=WORKPLACE_TYPES.get(as_text(job.get("workplaceType")), ""),
        ))
    return offers
