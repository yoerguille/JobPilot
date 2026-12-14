import re
from xml.etree import ElementTree

from ..offer import Offer
from .common import BoardError, cached_feed, fetch_data, html_to_text, is_posting_url, portal_request


SPANISH_PROVINCES = {
    "A Coruña", "Álava", "Albacete", "Alicante", "Almería", "Asturias", "Ávila", "Badajoz",
    "Baleares", "Barcelona", "Bizkaia", "Burgos", "Cáceres", "Cádiz", "Cantabria", "Castellón",
    "Ceuta", "Ciudad Real", "Córdoba", "Cuenca", "Gipuzkoa", "Girona", "Granada", "Guadalajara",
    "Huelva", "Huesca", "Jaén", "La Rioja", "Las Palmas", "León", "Lleida", "Lugo", "Madrid",
    "Málaga", "Melilla", "Murcia", "Navarra", "Ourense", "Palencia", "Pontevedra", "Salamanca",
    "Segovia", "Sevilla", "Soria", "Sta. Cruz de Tenerife", "Tarragona", "Teruel", "Toledo",
    "Valencia", "Valladolid", "Zamora", "Zaragoza",
}


@cached_feed(15 * 60)
def fetch_board(timeout):
    request = portal_request("https://www.tecnoempleo.com/alertas-empleo-rss.php", "application/rss+xml")
    try:
        channel = fetch_data(request, timeout, ElementTree.parse).find("channel")
    except (ElementTree.ParseError, LookupError) as error:
        raise BoardError("Tecnoempleo no devolvió un RSS válido.") from error
    if channel is None:
        raise BoardError("Falta el canal RSS de Tecnoempleo.")
    offers = []
    for item in channel.findall("item"):
        title, url = item.findtext("title", "").strip(), item.findtext("link", "").strip()
        if not title or not is_posting_url(url):
            continue
        lines = re.split(r"<br\s*/?>", item.findtext("description", ""), flags=re.I)
        fields = {}
        description = []
        for raw in lines:
            line = html_to_text(raw).strip()
            label, _, value = line.partition(":")
            if label.strip() in {"Empresa", "Provincia", "Población"}:
                fields[label.strip()] = value.strip()
            elif label.strip() == "Experiencia" and re.fullmatch(r"\d+(?:-\d+)? años?", value.strip()):
                description.append(f"{value.strip()} de experiencia")
            elif line and not line.startswith("Descubre más:"):
                description.append(line)
        province = fields.get("Provincia", "")
        city = fields.get("Población", "")
        location = ", ".join(dict.fromkeys(part for part in (city, province) if part))
        offers.append(Offer(
            title=title, company=fields.get("Empresa", ""), source="Tecnoempleo", url=url,
            location=location, country_code="ES" if province in SPANISH_PROVINCES else "",
            description="\n".join(description),
        ))
    return offers
