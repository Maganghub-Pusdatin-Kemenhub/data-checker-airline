import re

import pycountry

COUNTRIES = list(pycountry.countries)
ISO2 = {c.alpha_2 for c in COUNTRIES}
ISO3 = {c.alpha_3: c.alpha_2 for c in COUNTRIES}
NAME = {}
for c in COUNTRIES:
    for n in (c.name, getattr(c, "common_name", None), getattr(c, "official_name", None)):
        if n:
            NAME[n.upper()] = c.alpha_2

PATCH = {
    "HONG KONG (CHINA)": "HK",
    "TIMOR-LESTE, DEMOCRATIC REPUBLIC OF": "TL",
    "COLOMBIA, REPUBLIC OF": "CO",
    "FRANCE, FRENCH REPUBLIC": "FR",
    "NETHERLANDS, KINGDOM OF THE": "NL",
    "PORTUGAL, PORTUGUESE REPUBLIC": "PT",
    "POLAND, REPUBLIC OF": "PL",
    "SPAIN, SPANISH STATE": "ES",
    "PHILIPPINES, REPUBLIC OF THE": "PH",
    "ITALY, ITALIAN REPUBLIC": "IT",
}


def map_nationality(code):
    c = str(code).strip().upper()
    if not c or c == "NAN":
        return None
    if c in ISO2:
        return c
    if c in ISO3:
        return ISO3[c]
    if c in NAME:
        return NAME[c]
    base = re.sub(r"\(.*\)", "", c).strip(" ,.")
    if base in NAME:
        return NAME[base]
    return PATCH.get(c)
