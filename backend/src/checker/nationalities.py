import re

import pycountry

# --- COUNTRY TABLES ---

COUNTRIES = list(pycountry.countries)
ISO2 = {country.alpha_2 for country in COUNTRIES}
ISO3 = {country.alpha_3: country.alpha_2 for country in COUNTRIES}

# This part indexes all pycountry English names, because exports often send full names instead of codes
NAME: dict[str, str] = {}
for country in COUNTRIES:                     # index every country variant in uppercase
    for name in (
        country.name,
        getattr(country, "common_name", None),
        getattr(country, "official_name", None),
    ):
        if name:
            NAME[name.upper()] = country.alpha_2

# Inverted formal names sent by HUBNET that pycountry does not index directly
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


# --- HELPERS ---

# Function to map a raw nationality text to ISO2, because reports normalize country codes for display
def map_nationality(code: object) -> str | None:
    raw = str(code).strip().upper()
    if not raw or raw == "NAN":                # stop early when source sent empty or NaN
        return None
    if raw in ISO2:
        return raw
    if raw in ISO3:
        return ISO3[raw]
    if raw in NAME:
        return NAME[raw]

    # Try without parenthetical suffixes like "(CHINA)" before falling back to manual patches
    base = re.sub(r"\(.*\)", "", raw).strip(" ,.")
    if base in NAME:
        return NAME[base]
    return PATCH.get(raw)
