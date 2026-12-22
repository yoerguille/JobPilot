"""Compare explicit advertised pay with a preference, without converting units."""

import re
from decimal import Decimal

from django.utils.formats import number_format

from .matching import normalize


CURRENCIES = {"€": "EUR", "eur": "EUR", "euro": "EUR", "euros": "EUR", "usd": "USD", "gbp": "GBP", "£": "GBP", "chf": "CHF"}
CURRENCY = r"(?:€|£|euros?|eur|usd|gbp|chf)"
AMOUNT = r"\d{1,3}(?:[., ]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?"
RANGE = re.compile(
    rf"(?<![\w.,])(?P<before>{CURRENCY})?\s*(?P<low>{AMOUNT})\s*(?P<k1>k)?\s*(?P<unit>{CURRENCY})?"
    rf"(?:\s*(?:[-–—]|a|y|to|and)\s*(?P<before2>{CURRENCY})?\s*(?P<high>{AMOUNT})"
    rf"\s*(?P<k2>k)?\s*(?P<unit2>{CURRENCY})?)?(?![\w]|\.\d|,\d)"
)
BASIS = {"gross": r"\b(?:brut[oa]s?|gross)\b", "net": r"\b(?:net[oa]s?|net)\b"}
PERIOD = {
    "year": r"\b(?:anual(?:es)?|ano|annual(?:ly)?|year(?:ly)?|annum|yr)\b",
    "month": r"\b(?:mensual(?:es)?|mes|month(?:ly)?)\b",
    "hour": r"\b(?:hora|hour(?:ly)?|hr)\b|/h\b",
}


def amount(raw, thousands):
    number = re.sub(r"[., ](?=\d{3}(?:\D|$))", "", raw).replace(",", ".")
    return Decimal(number) * (1000 if thousands else 1)


def pay_label(preference):
    def display(value):
        return number_format(value, 0 if value == int(value) else 2, force_grouping=True)

    low, high = preference.minimum, preference.maximum
    if low is not None and high is not None:
        value = f"{display(low)} – {display(high)}"
    elif low is not None:
        value = f"Desde {display(low)}"
    else:
        value = f"Hasta {display(high)}"
    return (f"{value} {preference.currency} · {preference.get_basis_display().lower()} · "
            f"{preference.get_period_display().lower()}")


def advertised_pay(description):
    offers = []
    for line in re.split(r"[\n;!?]|[.]\s+", description):
        text = normalize(line)
        for hit in RANGE.finditer(text):
            units = {CURRENCIES[unit] for unit in hit.group("before", "unit", "before2", "unit2") if unit}
            if not units:
                continue
            context = text[max(0, hit.start() - 40):hit.end() + 40]
            if re.search(r"\b(?:bonus|dietas|presupuesto|ayuda|formacion|ticket|allowance)\b", context):
                continue
            basis = {key for key, pattern in BASIS.items() if re.search(pattern, context)}
            period = {key for key, pattern in PERIOD.items() if re.search(pattern, context)}
            low = amount(hit["low"], hit["k1"] or (hit["k2"] and len(hit["low"]) <= 3))
            high = amount(hit["high"], hit["k2"]) if hit["high"] else low
            if not hit["high"]:
                prefix = text[:hit.start()].strip()
                if re.search(r"\b(?:desde|from|a partir de|at least|minimum|minimo)$", prefix):
                    high = None
                elif re.search(r"\b(?:hasta|up to|maximum|maximo)$", prefix):
                    low = None
            excerpt = line[max(0, hit.start() - 20):hit.end() + 30].strip()
            offers.append((units, basis, period, low, high, excerpt))
    return offers


def annual_minimum(description):
    """Sort only explicit, comparable annual gross salaries in euros."""
    if not re.search(CURRENCY, description, re.I):
        return None
    offers = advertised_pay(description)
    if len(offers) != 1:
        return None
    units, basis, period, low, high, _ = offers[0]
    if units != {"EUR"} or basis != {"gross"} or period != {"year"}:
        return None
    if low is not None and (high is None or high >= low):
        return low


def compare_pay(preference, description):
    """Report partial overlap and missing or mixed units as unresolved."""
    offers = advertised_pay(description)
    if not offers:
        return None, "Salario sin concretar."
    if len(offers) != 1:
        return None, "Hay varios importes. Confirma la banda salarial."
    units, basis, period, low, high, excerpt = offers[0]
    if (units != {preference.currency} or basis != {preference.basis} or period != {preference.period}
            or (low is not None and high is not None and low > high)):
        return None, f"Importe, moneda, base o periodo sin confirmar o no comparables. «{excerpt}»"
    if ((high is not None and preference.minimum is not None and high < preference.minimum)
            or (low is not None and preference.maximum is not None and low > preference.maximum)):
        return False, f"Fuera de la franja indicada. «{excerpt}»"
    if ((preference.minimum is None or (low is not None and low >= preference.minimum))
            and (preference.maximum is None or (high is not None and high <= preference.maximum))):
        return True, f"Dentro de la franja indicada. «{excerpt}»"
    return None, f"Confirma la cifra final. «{excerpt}»"
